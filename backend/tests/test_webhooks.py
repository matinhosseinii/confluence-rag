import asyncio
import json
import logging
import math
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.models import (ChangeEvent, Group, WebhookDeliveryState,
                           WebhookOutbox)
from app.webhooks.destination import (ResolvedDestination, UnsafeDestination,
                                      parsed_destination, resolve_destination)
from app.webhooks.http_client import PinnedWebhookClient, WebhookResponse
from app.webhooks import http_client
from app.webhooks.signing import signature, verify
from app.webhooks import worker
from test_auth import login


def webhook_settings(**overrides):
    values = dict(postgres_db='unused', postgres_user='unused', postgres_password='unused',
                  minio_endpoint='unused', minio_access_key='unused', minio_secret_key='unused',
                  minio_bucket='unused', webhook_url='https://receiver.example/hook',
                  webhook_allowed_hosts=['receiver.example'],
                  webhook_signing_secrets=[SecretStr('current-secret'), SecretStr('old-secret')],
                  webhook_backoff_base_seconds=.1, webhook_backoff_max_seconds=10,
                  webhook_max_attempts=3)
    values.update(overrides)
    return Settings(**values)


def delivery(attempt=1):
    return {'id': uuid4(), 'sequence': 42,
            'event_created_at': datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
            'attempt': attempt, 'claim_token': uuid4()}


def test_transactional_outbox_and_rollback_preserve_sequence_semantics(database):
    factory = database[0]
    with factory() as db:
        before_events = db.scalar(select(func.count()).select_from(ChangeEvent))
        before_outbox = db.scalar(select(func.count()).select_from(WebhookOutbox))
        db.add(Group(name='rolled-back-webhook'))
        db.flush()
        event = db.scalars(select(ChangeEvent).order_by(ChangeEvent.sequence.desc())).first()
        outbox = db.scalar(select(WebhookOutbox).where(WebhookOutbox.change_sequence == event.sequence))
        assert outbox is not None and outbox.state == WebhookDeliveryState.pending
        rolled_back_sequence = event.sequence
        db.rollback()
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ChangeEvent)) == before_events
        assert db.scalar(select(func.count()).select_from(WebhookOutbox)) == before_outbox
        db.add(Group(name='committed-webhook'))
        db.commit()
        event = db.scalars(select(ChangeEvent).order_by(ChangeEvent.sequence.desc())).first()
        assert event.sequence > rolled_back_sequence
        assert db.scalar(select(WebhookOutbox).where(
            WebhookOutbox.change_sequence == event.sequence)) is not None


def test_0005_preserves_0004_capture_trigger_and_adds_independent_outbox():
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Requires dedicated disposable PostgreSQL')
    schema = 'webhook_trigger_test_' + uuid4().hex
    bootstrap = create_engine(url)
    with bootstrap.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(url, connect_args={'options': f'-csearch_path={schema}'})
    cfg = Config('alembic.ini')
    try:
        with engine.connect() as connection:
            cfg.attributes['connection'] = connection
            command.upgrade(cfg, '0004_integration')
            before = connection.scalar(text(
                "SELECT pg_get_functiondef('capture_kb_change()'::regprocedure)"))
            connection.commit()
            command.upgrade(cfg, '0005_webhook_outbox')
            after = connection.scalar(text(
                "SELECT pg_get_functiondef('capture_kb_change()'::regprocedure)"))
            assert after == before
            assert connection.scalar(text("SELECT count(*) FROM pg_trigger "
                "WHERE tgname='enqueue_webhook_delivery' AND NOT tgisinternal")) == 1
            group_id = uuid4()
            connection.execute(text('INSERT INTO groups(id,name) VALUES (:id,:name)'),
                               {'id': group_id, 'name': 'trigger-compatibility'})
            event = connection.execute(text('SELECT sequence,event_type,resource_type,resource_id '
                                            'FROM change_events')).one()
            assert (event.event_type, event.resource_type, event.resource_id) == (
                'group.insert', 'group', group_id)
            assert connection.scalar(text('SELECT count(*) FROM audit_logs')) == 1
            assert connection.scalar(text('SELECT count(*) FROM webhook_outbox '
                                          'WHERE change_sequence=:sequence'),
                                     {'sequence': event.sequence}) == 1
            connection.rollback()
            assert connection.scalar(text('SELECT count(*) FROM webhook_outbox')) == 0
            connection.rollback()
            cfg.attributes['connection'] = connection
            command.downgrade(cfg, 'base')
    finally:
        engine.dispose()
        with bootstrap.begin() as connection:
            connection.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        bootstrap.dispose()


def test_hmac_exact_bytes_timestamp_window_and_rotation():
    payload = b'{"checkpoint":42}'
    expected = signature('current-secret', '1700000000', payload)
    assert expected.startswith('v1=') and len(expected) == 67
    assert verify(payload, '1700000000', expected, ['current-secret'], 300, 1700000200)
    assert verify(payload, '1700000000', signature('old-secret', '1700000000', payload),
                  ['current-secret', 'old-secret'], 300, 1700000000)
    assert not verify(payload + b' ', '1700000000', expected, ['current-secret'], 300, 1700000000)
    assert not verify(payload, '1700000000', expected, ['current-secret'], 300, 1700000301)
    assert not verify(payload, 'invalid', expected, ['current-secret'], 300, 1700000000)


@pytest.mark.parametrize('url', [
    'http://receiver.example/hook', 'https://user:pass@receiver.example/hook',
    'https://receiver.example/hook#fragment', 'https://other.example/hook'])
def test_destination_static_rejection(url):
    with pytest.raises(UnsafeDestination):
        parsed_destination(url, ['receiver.example'], False)


def test_destination_rejects_private_resolution_and_allows_explicit_dev(monkeypatch):
    monkeypatch.setattr('socket.getaddrinfo', lambda *args, **kwargs:
                        [(2, 1, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(UnsafeDestination, match='non_public_address'):
        resolve_destination('https://receiver.example/hook', ['receiver.example'], False)
    assert resolve_destination('http://receiver:8000/hook', ['receiver'], True).hostname == 'receiver'


def test_dns_rebinding_cannot_change_connected_address(monkeypatch):
    answers = iter(['93.184.216.34', '127.0.0.1'])
    lookups = []
    def resolve(*args, **kwargs):
        address = next(answers)
        lookups.append(address)
        return [(2, 1, 6, '', (address, 443))]
    connected = []
    class Reader:
        async def readuntil(self, separator):
            return b'HTTP/1.1 204 No Content\r\n\r\n'
    class Transport:
        def abort(self): pass
    class Writer:
        transport = Transport()
        def write(self, data): pass
        async def drain(self): pass
        def close(self): pass
    monkeypatch.setattr('socket.getaddrinfo', resolve)
    async def opened(destination, address):
        connected.append((destination.hostname, address))
        return Reader(), Writer()
    monkeypatch.setattr('app.webhooks.http_client.open_stream', opened)
    client = PinnedWebhookClient(webhook_settings())
    asyncio.run(client.post('https://receiver.example/hook', b'{}', {}))
    assert lookups == ['93.184.216.34']
    assert connected == [('receiver.example', '93.184.216.34')]


def test_pinned_https_uses_allowlisted_hostname_for_tls(monkeypatch):
    destination = ResolvedDestination(
        parsed_destination('https://receiver.example/hook', ['receiver.example'], False),
        ('93.184.216.34',))
    calls = []
    class Socket:
        family = socket.AF_INET
        def close(self): calls.append(('close',))
    async def connect(sock, address, port):
        calls.append(('connect', address, port))
    async def open_connection(**kwargs):
        calls.append(('tls', kwargs['server_hostname'], kwargs['sock']))
        return object(), object()
    monkeypatch.setattr('app.webhooks.http_client.create_literal_socket',
                        lambda address: (Socket(), (address, 0)))
    monkeypatch.setattr('app.webhooks.http_client.connect_literal', connect)
    monkeypatch.setattr('asyncio.open_connection', open_connection)
    asyncio.run(http_client.open_stream(destination, '93.184.216.34'))
    assert ('connect', '93.184.216.34', 443) in calls
    assert any(call[:2] == ('tls', 'receiver.example') for call in calls)


class SlowReader:
    def __init__(self, delay):
        self.delay = delay

    async def readuntil(self, separator):
        await asyncio.sleep(self.delay)
        return b'HTTP/1.1 204 No Content\r\n\r\n'


class TrackingTransport:
    def __init__(self):
        self.aborted = False

    def abort(self):
        self.aborted = True


class SlowWriter:
    def __init__(self, drain_delay=0):
        self.transport = TrackingTransport()
        self.drain_delay = drain_delay
        self.closed = False
        self.written = b''

    def write(self, data):
        self.written += data

    async def drain(self):
        await asyncio.sleep(self.drain_delay)

    def close(self):
        self.closed = True


def pinned_destination():
    return ResolvedDestination(
        parsed_destination('https://receiver.example/hook', ['receiver.example'], False),
        ('93.184.216.34',))


def test_slow_response_headers_obey_absolute_deadline_and_abort(monkeypatch):
    writer = SlowWriter()
    monkeypatch.setattr(http_client, 'resolve_destination', lambda *args: pinned_destination())
    async def opened(*args):
        return SlowReader(1), writer
    monkeypatch.setattr(http_client, 'open_stream', opened)
    client = PinnedWebhookClient(webhook_settings(
        webhook_total_timeout_seconds=.05, webhook_read_timeout_seconds=1))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(client.post('https://receiver.example/hook', b'{}', {}))
    assert time.monotonic() - started < .5
    assert writer.transport.aborted and writer.closed


def test_slow_dns_expires_without_opening_socket(monkeypatch):
    opened = []
    def slow_resolution(*args):
        time.sleep(1)
        return pinned_destination()
    monkeypatch.setattr(http_client, 'resolve_destination', slow_resolution)
    async def open_after_dns(*args):
        opened.append(True)
    monkeypatch.setattr(http_client, 'open_stream', open_after_dns)
    client = PinnedWebhookClient(webhook_settings(webhook_total_timeout_seconds=.05))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(client.post('https://receiver.example/hook', b'{}', {}))
    assert time.monotonic() - started < .5
    assert opened == []


def test_transport_rejects_oversized_request_and_response_metadata():
    destination = pinned_destination()
    with pytest.raises(ValueError, match='payload'):
        http_client.request_bytes(destination,
                                  b'x' * (http_client.MAX_PAYLOAD_BYTES + 1), {})
    with pytest.raises(ValueError, match='response headers'):
        http_client.parse_response_headers(
            b'HTTP/1.1 200 OK\r\nX-Fill: ' +
            b'x' * http_client.MAX_RESPONSE_HEADER_BYTES + b'\r\n\r\n')


def test_slow_request_consumption_obeys_absolute_deadline_and_abort(monkeypatch):
    writer = SlowWriter(drain_delay=1)
    monkeypatch.setattr(http_client, 'resolve_destination', lambda *args: pinned_destination())
    async def opened(*args):
        return SlowReader(0), writer
    monkeypatch.setattr(http_client, 'open_stream', opened)
    client = PinnedWebhookClient(webhook_settings(
        webhook_total_timeout_seconds=.05, webhook_write_timeout_seconds=1))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(client.post('https://receiver.example/hook', b'{}', {}))
    assert time.monotonic() - started < .5
    assert writer.written and writer.transport.aborted and writer.closed


def test_tls_handshake_delay_closes_socket_at_deadline(monkeypatch):
    closed = []
    class Socket:
        family = socket.AF_INET
        def close(self): closed.append(True)
    monkeypatch.setattr(http_client, 'resolve_destination', lambda *args: pinned_destination())
    monkeypatch.setattr(http_client, 'create_literal_socket',
                        lambda address: (Socket(), (address, 0)))
    async def connected(*args): pass
    async def slow_tls(**kwargs):
        await asyncio.sleep(1)
    monkeypatch.setattr(http_client, 'connect_literal', connected)
    monkeypatch.setattr('asyncio.open_connection', slow_tls)
    client = PinnedWebhookClient(webhook_settings(
        webhook_total_timeout_seconds=.05, webhook_connect_timeout_seconds=1))
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(client.post('https://receiver.example/hook', b'{}', {}))
    assert time.monotonic() - started < .5
    assert closed


def test_timeout_aborts_transport_before_database_claim_release(monkeypatch):
    writer = SlowWriter(drain_delay=1)
    monkeypatch.setattr(http_client, 'resolve_destination', lambda *args: pinned_destination())
    async def opened(*args):
        return SlowReader(0), writer
    monkeypatch.setattr(http_client, 'open_stream', opened)
    completion_observations = []
    monkeypatch.setattr(worker, 'finish', lambda *args, **kwargs:
                        completion_observations.append(writer.transport.aborted) or True)
    settings = webhook_settings(webhook_total_timeout_seconds=.05,
                                webhook_write_timeout_seconds=1)
    asyncio.run(worker.deliver(PinnedWebhookClient(settings), delivery(), settings))
    assert completion_observations == [True]


def test_lease_covers_delivery_deadline_and_cleanup_margin():
    webhook_settings(webhook_total_timeout_seconds=55,
                     webhook_lease_cleanup_margin_seconds=10,
                     webhook_lease_seconds=65)
    with pytest.raises(ValueError, match='cleanup margin'):
        webhook_settings(webhook_total_timeout_seconds=55,
                         webhook_lease_cleanup_margin_seconds=10,
                         webhook_lease_seconds=64)


@pytest.mark.parametrize('field,value', [
    ('webhook_backoff_base_seconds', math.nan),
    ('webhook_backoff_max_seconds', math.inf),
    ('webhook_total_timeout_seconds', -math.inf),
])
def test_non_finite_timing_configuration_rejected(field, value):
    with pytest.raises(ValueError):
        webhook_settings(**{field: value})


class ResponseClient:
    def __init__(self, response=None, exception=None):
        self.response = response
        self.exception = exception
        self.requests = []

    async def post(self, url, content, headers):
        self.requests.append((url, content, headers))
        if self.exception:
            raise self.exception
        return self.response


def run_delivery(monkeypatch, response=None, exception=None, attempt=1, **settings):
    outcomes = []
    monkeypatch.setattr(worker, 'finish', lambda item, state, **kw: outcomes.append((state, kw)) or True)
    client = ResponseClient(response, exception)
    asyncio.run(worker.deliver(client, delivery(attempt), webhook_settings(**settings)))
    return client, outcomes


def test_success_contract_acknowledgment_and_duplicate_safety(monkeypatch):
    response = WebhookResponse(204, {})
    first, outcomes = run_delivery(monkeypatch, response=response)
    second, second_outcomes = run_delivery(monkeypatch, response=response)
    assert outcomes[0][0] == WebhookDeliveryState.succeeded
    assert second_outcomes[0][0] == WebhookDeliveryState.succeeded
    body = first.requests[0][1]
    assert b'"schema_version":"1.0"' in body and b'"event_timestamp":"2026-01-02T03:04:05Z"' in body
    headers = first.requests[0][2]
    assert json.loads(body)['delivery_id'] == headers['X-Mock-KB-Webhook-Delivery']
    assert headers['X-Mock-KB-Webhook-Signature'] == signature(
        'current-secret', headers['X-Mock-KB-Webhook-Timestamp'], body)
    assert first.requests[0][0] == 'https://receiver.example/hook'
    assert second.requests  # Repeated delivery is intentionally accepted/idempotent by delivery_id.


def test_retryable_failure_retry_after_and_exhaustion(monkeypatch):
    fixed = datetime(2026, 2, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(worker, 'utcnow', lambda: fixed)
    _, outcomes = run_delivery(monkeypatch, response=WebhookResponse(429, {'retry-after': '7'}))
    assert outcomes[0][0] == WebhookDeliveryState.pending
    assert outcomes[0][1]['next_attempt_at'] == fixed + timedelta(seconds=7)
    _, exhausted = run_delivery(monkeypatch, response=WebhookResponse(503, {}), attempt=3)
    assert exhausted == [(WebhookDeliveryState.terminal, {'error_category': 'http_retryable'})]
    _, permanent = run_delivery(monkeypatch, response=WebhookResponse(400, {}))
    assert permanent == [(WebhookDeliveryState.terminal, {'error_category': 'http_permanent'})]


def test_retry_after_above_bound_is_terminal_not_retried_early(monkeypatch):
    _, outcomes = run_delivery(monkeypatch,
        response=WebhookResponse(503, {'retry-after': '11'}),
        webhook_backoff_max_seconds=10)
    assert outcomes == [(WebhookDeliveryState.terminal,
                         {'error_category': 'retry_after_exceeds_limit'})]


def test_retry_after_http_date_boundary_is_preserved(monkeypatch):
    fixed = datetime(2026, 2, 1, 0, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(worker, 'utcnow', lambda: fixed)
    _, outcomes = run_delivery(monkeypatch,
        response=WebhookResponse(503, {'retry-after': 'Sun, 01 Feb 2026 00:00:10 GMT'}),
        webhook_backoff_max_seconds=10)
    assert outcomes[0][1]['next_attempt_at'] == fixed + timedelta(seconds=10)


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-Infinity', '1.5', '+2', ''])
def test_invalid_or_non_finite_retry_after_uses_bounded_backoff(monkeypatch, value):
    fixed = datetime(2026, 2, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(worker, 'utcnow', lambda: fixed)
    monkeypatch.setattr(worker, 'retry_delay', lambda *args: 4)
    _, outcomes = run_delivery(monkeypatch,
        response=WebhookResponse(503, {'retry-after': value}))
    assert outcomes[0][0] == WebhookDeliveryState.pending
    assert outcomes[0][1]['next_attempt_at'] == fixed + timedelta(seconds=4)


def test_database_completion_runs_off_event_loop_thread(monkeypatch):
    loop_thread = threading.get_ident()
    completion_threads = []
    monkeypatch.setattr(worker, 'finish',
                        lambda *args, **kwargs: completion_threads.append(threading.get_ident()) or True)
    asyncio.run(worker.deliver(ResponseClient(WebhookResponse(204, {})), delivery(),
                               webhook_settings()))
    assert completion_threads and completion_threads[0] != loop_thread


def test_timeout_is_bounded_and_retryable(monkeypatch):
    _, outcomes = run_delivery(monkeypatch, exception=TimeoutError('timed out'))
    assert outcomes[0][0] == WebhookDeliveryState.pending
    assert outcomes[0][1]['error_category'] == 'timeout'


def test_redirect_is_not_success(monkeypatch):
    _, outcomes = run_delivery(monkeypatch, response=WebhookResponse(302, {
        'location': 'http://127.0.0.1/private'}))
    assert outcomes == [(WebhookDeliveryState.terminal, {'error_category': 'http_permanent'})]


def test_no_response_body_or_secret_in_logs(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger='mock_kb.webhook')
    run_delivery(monkeypatch, exception=OSError('PRIVATE-RESPONSE-BODY'))
    rendered = caplog.text
    assert 'PRIVATE-RESPONSE-BODY' not in rendered
    assert 'current-secret' not in rendered and 'old-secret' not in rendered


def isolate_new_delivery(db):
    """Make fixture-generated deliveries ineligible before creating a target."""
    db.execute(update(WebhookOutbox).where(
        WebhookOutbox.state == WebhookDeliveryState.pending).values(
            state=WebhookDeliveryState.succeeded,
            delivered_at=worker.utcnow()))


def test_claim_and_expired_lease_recovery(database, monkeypatch):
    factory = database[0]
    with factory() as db:
        isolate_new_delivery(db)
        group = Group(name='lease-recovery')
        db.add(group)
        db.commit()
        row = db.scalar(select(WebhookOutbox).join(
            ChangeEvent, ChangeEvent.sequence == WebhookOutbox.change_sequence).where(
                ChangeEvent.resource_id == group.id))
        assert row is not None
        row.state = WebhookDeliveryState.in_progress
        row.claim_token = uuid4()
        row.lease_expires_at = worker.utcnow() - timedelta(seconds=1)
        db.commit()
        row_id = row.id
    monkeypatch.setattr(worker, 'get_session_factory', lambda: factory)
    recovered = worker.claim_one(60, 3)
    assert recovered['id'] == row_id and recovered['attempt'] == 1
    # A live lease cannot be concurrently reclaimed.
    assert worker.claim_one(60, 3) is None
    assert worker.finish(recovered, WebhookDeliveryState.succeeded)
    with factory() as db:
        assert db.get(WebhookOutbox, row_id).state == WebhookDeliveryState.succeeded


def test_crash_on_final_attempt_becomes_terminal(database, monkeypatch):
    factory = database[0]
    with factory() as db:
        isolate_new_delivery(db)
        group = Group(name='final-attempt-crash')
        db.add(group)
        db.commit()
        row = db.scalar(select(WebhookOutbox).join(
            ChangeEvent, ChangeEvent.sequence == WebhookOutbox.change_sequence).where(
                ChangeEvent.resource_id == group.id))
        assert row is not None
        row.state = WebhookDeliveryState.in_progress
        row.attempt_count = 3
        row.claim_token = uuid4()
        row.lease_expires_at = worker.utcnow() - timedelta(seconds=1)
        db.commit()
        row_id = row.id
    monkeypatch.setattr(worker, 'get_session_factory', lambda: factory)
    assert worker.claim_one(60, 3) is None
    with factory() as db:
        row = db.get(WebhookOutbox, row_id)
        assert row.state == WebhookDeliveryState.terminal
        assert row.last_error_category == 'retry_exhausted_after_crash'


def test_concurrent_workers_claim_a_delivery_once(monkeypatch):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Requires dedicated disposable PostgreSQL')
    schema = 'webhook_claim_test_' + uuid4().hex
    bootstrap = create_engine(url)
    with bootstrap.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(url, connect_args={'options': f'-csearch_path={schema}'})
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    cfg = Config('alembic.ini')
    try:
        with engine.connect() as connection:
            cfg.attributes['connection'] = connection
            command.upgrade(cfg, 'head')
        with factory.begin() as db:
            db.add(Group(name='one-concurrent-row'))
        monkeypatch.setattr(worker, 'get_session_factory', lambda: factory)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: worker.claim_one(60, 3), range(2)))
        claimed = [item for item in results if item is not None]
        assert len(claimed) == 1
        with factory() as db:
            row = db.scalar(select(WebhookOutbox))
            assert row.state == WebhookDeliveryState.in_progress
            assert row.claim_token == claimed[0]['claim_token']
        with engine.connect() as connection:
            cfg.attributes['connection'] = connection
            command.downgrade(cfg, 'base')
    finally:
        engine.dispose()
        with bootstrap.begin() as connection:
            connection.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        bootstrap.dispose()


def test_operational_status_and_controlled_terminal_retry(client, database):
    login(client)
    factory = database[0]
    with factory() as db:
        db.add(Group(name='terminal-retry'))
        db.commit()
        row = db.scalars(select(WebhookOutbox).order_by(WebhookOutbox.change_sequence.desc())).first()
        row.state = WebhookDeliveryState.terminal
        row.attempt_count = 3
        row.last_error_category = 'timeout'
        db.commit()
        row_id = row.id
    status = client.get('/api/v1/webhooks/status').json()
    assert status['terminal'] >= 1 and status['total_attempts'] >= 3
    response = client.post(f'/api/v1/webhooks/{row_id}/retry')
    assert response.status_code == 202 and response.json()['state'] == 'pending'
    assert client.post(f'/api/v1/webhooks/{row_id}/retry').status_code == 409
