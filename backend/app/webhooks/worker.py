import asyncio
import email.utils
import json
import logging
import math
import random
import signal
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.models import WebhookOutbox, WebhookDeliveryState
from app.db.session import get_session_factory
from app.webhooks.destination import UnsafeDestination, parsed_destination
from app.webhooks.http_client import PinnedWebhookClient
from app.webhooks.signing import DELIVERY_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, signature

logger = logging.getLogger('mock_kb.webhook')
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


def utcnow():
    return datetime.now(timezone.utc)


def claim_one(lease_seconds: int, max_attempts: int):
    """Atomically claim one due/recoverable row; SKIP LOCKED permits many workers."""
    token = uuid.uuid4()
    now = utcnow()
    with get_session_factory()() as db, db.begin():
        # A request that crashed on its last allowed attempt cannot be retried
        # forever through lease recovery.
        db.execute(update(WebhookOutbox).where(
            WebhookOutbox.state == WebhookDeliveryState.in_progress,
            WebhookOutbox.lease_expires_at < now,
            WebhookOutbox.attempt_count >= max_attempts).values(
                state=WebhookDeliveryState.terminal, claim_token=None,
                lease_expires_at=None, last_error_category='retry_exhausted_after_crash'))
        candidate = db.scalar(
            select(WebhookOutbox.id).where(
                (WebhookOutbox.attempt_count < max_attempts) & (
                ((WebhookOutbox.state == WebhookDeliveryState.pending) &
                 (WebhookOutbox.next_attempt_at <= now)) |
                ((WebhookOutbox.state == WebhookDeliveryState.in_progress) &
                 (WebhookOutbox.lease_expires_at < now)))
            ).order_by(WebhookOutbox.change_sequence).with_for_update(skip_locked=True).limit(1))
        if candidate is None:
            return None
        row = db.get(WebhookOutbox, candidate)
        row.state = WebhookDeliveryState.in_progress
        row.claim_token = token
        row.lease_expires_at = now + timedelta(seconds=lease_seconds)
        row.attempt_count += 1
        db.flush()
        return {'id': row.id, 'sequence': row.change_sequence,
                'event_created_at': row.event_created_at, 'attempt': row.attempt_count,
                'claim_token': token}


def finish(delivery, state, *, next_attempt_at=None, error_category=None):
    values = {'state': state, 'claim_token': None, 'lease_expires_at': None,
              'last_error_category': error_category}
    if next_attempt_at is not None:
        values['next_attempt_at'] = next_attempt_at
    if state == WebhookDeliveryState.succeeded:
        values['delivered_at'] = utcnow()
    with get_session_factory()() as db, db.begin():
        result = db.execute(update(WebhookOutbox).where(
            WebhookOutbox.id == delivery['id'],
            WebhookOutbox.state == WebhookDeliveryState.in_progress,
            WebhookOutbox.claim_token == delivery['claim_token']).values(**values))
        return result.rowcount == 1


def retry_after(value: str | None, now: datetime):
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        # Keep arbitrary-size valid delta-seconds as an integer. Values beyond
        # policy become terminal before timedelta construction.
        return int(value)
    else:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            seconds = (parsed - now).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


def retry_delay(attempt: int, base: float, maximum: float):
    ceiling = min(maximum, base * (2 ** max(0, attempt - 1)))
    return random.uniform(0, ceiling)


async def complete(delivery, state, **values):
    return await asyncio.to_thread(finish, delivery, state, **values)


async def deliver(client, delivery, settings):
    payload = json.dumps({
        'schema_version': '1.0',
        'delivery_id': str(delivery['id']),
        'checkpoint': delivery['sequence'],
        'event_timestamp': delivery['event_created_at'].isoformat().replace('+00:00', 'Z'),
    }, sort_keys=True, separators=(',', ':')).encode('utf-8')
    timestamp = str(int(utcnow().timestamp()))
    secret = settings.webhook_signing_secrets[0].get_secret_value()
    headers = {
        'Content-Type': 'application/json',
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: signature(secret, timestamp, payload),
        DELIVERY_HEADER: str(delivery['id']),
    }
    try:
        response = await client.post(settings.webhook_url, content=payload, headers=headers)
        if 200 <= response.status_code < 300:
            await complete(delivery, WebhookDeliveryState.succeeded)
            return
        retryable = response.status_code in RETRYABLE_STATUS
        category = 'http_retryable' if retryable else 'http_permanent'
        schedule_from = utcnow()
        delay = retry_after(response.headers.get('retry-after'), schedule_from) if retryable else None
    except UnsafeDestination:
        retryable, category, delay, schedule_from = False, 'unsafe_destination', None, utcnow()
    except TimeoutError:
        retryable, category, delay, schedule_from = True, 'timeout', None, utcnow()
    except OSError:
        retryable, category, delay, schedule_from = True, 'transport_error', None, utcnow()
    except ValueError:
        retryable, category, delay, schedule_from = False, 'http_protocol_error', None, utcnow()
    exhausted = delivery['attempt'] >= settings.webhook_max_attempts
    if delay is not None and delay > settings.webhook_backoff_max_seconds:
        retryable, category = False, 'retry_after_exceeds_limit'
    if not retryable or exhausted:
        await complete(delivery, WebhookDeliveryState.terminal, error_category=category)
        logger.warning('Webhook delivery reached terminal state category=%s', category)
        return
    if delay is None:
        delay = retry_delay(delivery['attempt'], settings.webhook_backoff_base_seconds,
                            settings.webhook_backoff_max_seconds)
        schedule_from = utcnow()
    await complete(delivery, WebhookDeliveryState.pending,
                   next_attempt_at=schedule_from + timedelta(seconds=delay),
                   error_category=category)


async def run():
    settings = get_settings()
    if not settings.webhook_url:
        raise RuntimeError('WEBHOOK_URL must be configured for the webhook worker')
    # Fail before claiming work if the immutable URL policy is invalid. Address
    # resolution and validation happen per attempt and the validated IP is pinned.
    parsed_destination(settings.webhook_url, settings.webhook_allowed_hosts,
                       settings.webhook_allow_private_dev)
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopping.set)
    client = PinnedWebhookClient(settings)
    try:
        tasks = set()
        while not stopping.is_set():
            completed = {task for task in tasks if task.done()}
            for task in completed:
                try:
                    task.result()
                except Exception:
                    logger.warning('Webhook delivery task failed category=internal_error')
            tasks -= completed
            while len(tasks) < settings.webhook_concurrency and not stopping.is_set():
                delivery = await asyncio.to_thread(claim_one, settings.webhook_lease_seconds,
                                                   settings.webhook_max_attempts)
                if delivery is None:
                    break
                task = asyncio.create_task(deliver(client, delivery, settings))
                tasks.add(task)
            if not tasks:
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=settings.webhook_poll_seconds)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.wait(tasks, timeout=min(settings.webhook_poll_seconds, 1),
                                   return_when=asyncio.FIRST_COMPLETED)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        # The pinned client has no persistent sockets or proxy state to close.
        pass


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
