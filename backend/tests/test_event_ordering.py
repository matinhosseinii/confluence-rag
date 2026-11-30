"""Independent connections and actual commits; never share the savepoint fixture."""
import os
import json
import subprocess
import sys
import time
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import create_engine, text
from alembic.config import Config
from alembic import command


@pytest.mark.parametrize('first_outcome', ['commit', 'rollback'])
def test_concurrent_commit_order_and_restart_visibility(first_outcome):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Requires dedicated disposable PostgreSQL')
    schema = 'event_test_' + uuid4().hex
    bootstrap = create_engine(url)
    assert bootstrap.dialect.name == 'postgresql'
    with bootstrap.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(url, connect_args={'options': f'-csearch_path={schema}'})
    try:
        with engine.connect() as conn:
            cfg = Config('alembic.ini')
            cfg.attributes['connection'] = conn
            command.upgrade(cfg, 'head')
        started = Event()
        second_pid = []
        def second_writer():
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                second_pid.append(conn.scalar(text('SELECT pg_backend_pid()')))
                started.set()
                conn.execute(text("INSERT INTO groups VALUES (:id, 'second')"), {'id': uuid4()})
        with engine.connect() as first, ThreadPoolExecutor(max_workers=1) as pool:
            transaction = first.begin()
            first.execute(text("INSERT INTO groups VALUES (:id, 'first')"), {'id': uuid4()})
            first_sequence = first.scalar(text('SELECT max(sequence) FROM change_events'))
            future = pool.submit(second_writer)
            try:
                assert started.wait(5)
                with engine.connect() as reader:
                    assert reader.scalar(text('SELECT count(*) FROM change_events')) == 0
                    assert reader.scalar(text('SELECT count(*) FROM groups')) == 0
                    # Observe the second connection actually waiting on the
                    # transaction-scoped advisory lock. A thread-start signal
                    # alone could pass before the INSERT even reaches PostgreSQL.
                    deadline = time.monotonic() + 5
                    while not reader.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_locks "
                            "WHERE pid=:pid AND locktype='advisory' AND NOT granted)"),
                            {'pid': second_pid[0]}):
                        assert time.monotonic() < deadline, 'Second writer never waited on event lock'
                        time.sleep(.01)
                assert not future.done()
                if first_outcome == 'commit':
                    transaction.commit()
                else:
                    transaction.rollback()
            finally:
                if transaction.is_active:
                    transaction.rollback()
            future.result(timeout=15)
        engine.dispose()  # New pooled connections simulate application reconnection.
        durable_count = 2 if first_outcome == 'commit' else 1
        with engine.begin() as conn:
            rows = conn.execute(text('SELECT sequence,payload FROM change_events ORDER BY sequence')).all()
            assert len(rows) == durable_count
            if first_outcome == 'commit':
                assert rows[0].sequence == first_sequence < rows[1].sequence
            else:
                assert rows[0].sequence > first_sequence
                assert conn.scalar(text("SELECT count(*) FROM groups WHERE name='first'")) == 0
            assert conn.scalar(text('SELECT count(*) FROM change_events WHERE sequence > :s'), {'s': first_sequence}) == 1
        with engine.connect() as conn:
            tx = conn.begin()
            conn.execute(text("INSERT INTO groups VALUES (:a, 'rollback-a'), (:b, 'rollback-b')"),
                         {'a': uuid4(), 'b': uuid4()})
            assert conn.scalar(text('SELECT count(*) FROM change_events')) == durable_count + 2
            tx.rollback()
        a_id, b_id = uuid4(), uuid4()
        with engine.begin() as conn:
            assert conn.scalar(text('SELECT count(*) FROM change_events')) == durable_count
            conn.execute(text("INSERT INTO groups VALUES (:a, 'third'), (:b, 'fourth')"),
                         {'a': a_id, 'b': b_id})
        with engine.connect() as conn:
            sequences = conn.execute(text('SELECT sequence FROM change_events ORDER BY sequence')).scalars().all()
            assert len(sequences) == durable_count + 2 and sequences == sorted(set(sequences))
            assert sequences[durable_count] > sequences[durable_count - 1] + 1  # Safe rollback gaps.
            assert conn.execute(text('SELECT resource_id FROM change_events ORDER BY sequence')).scalars().all()[-2:] == [a_id, b_id]
            conn.rollback()
        # Each invocation creates and destroys an independent Python process.
        # No credentials are placed in argv/stdout; only durable event IDs leave it.
        environment = {**os.environ, 'EVENT_TEST_SCHEMA': schema}
        program = '''
import json, os
from uuid import uuid4
from sqlalchemy import create_engine, text
engine = create_engine(os.environ['TEST_DATABASE_URL'], hide_parameters=True,
    connect_args={'options': '-csearch_path=' + os.environ['EVENT_TEST_SCHEMA']})
if os.environ['EVENT_TEST_MODE'] == 'write':
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO groups VALUES (:id, 'process-writer')"), {'id': uuid4()})
with engine.connect() as connection:
    print(json.dumps(list(connection.execute(text(
        'SELECT sequence FROM change_events ORDER BY sequence')).scalars())))
engine.dispose()
'''
        for mode in ['write', 'read']:
            result = subprocess.run([sys.executable, '-c', program],
                                    env={**environment, 'EVENT_TEST_MODE': mode},
                                    capture_output=True, text=True, timeout=15)
            assert result.returncode == 0, 'Independent event reader failed (details withheld)'
            observed = json.loads(result.stdout)
            if mode == 'write':
                assert len(observed) == len(sequences) + 1
                assert observed[:-1] == sequences and observed[-1] > sequences[-1]
                sequences = observed
            else:
                # The producer process has exited. A new process must replay
                # its committed event as well as all earlier committed events.
                assert observed == sequences
        with engine.connect() as conn:
            cfg.attributes['connection'] = conn
            command.downgrade(cfg, 'base')
    finally:
        engine.dispose()
        with bootstrap.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        bootstrap.dispose()
