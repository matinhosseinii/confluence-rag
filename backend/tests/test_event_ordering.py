"""Independent connections and actual commits; never share the savepoint fixture."""
import os
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import create_engine, text
from alembic.config import Config
from alembic import command


def test_concurrent_commit_order_and_restart_visibility():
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
        def second_writer():
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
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
                assert not future.done()
                transaction.commit()
            finally:
                if transaction.is_active:
                    transaction.rollback()
            future.result(timeout=15)
        engine.dispose()  # New pooled connections simulate application reconnection.
        with engine.begin() as conn:
            rows = conn.execute(text('SELECT sequence,payload FROM change_events ORDER BY sequence')).all()
            assert len(rows) == 2 and rows[0].sequence == first_sequence < rows[1].sequence
            assert conn.scalar(text('SELECT count(*) FROM change_events WHERE sequence > :s'), {'s': first_sequence}) == 1
        with engine.connect() as conn:
            tx = conn.begin()
            conn.execute(text("INSERT INTO groups VALUES (:a, 'rollback-a'), (:b, 'rollback-b')"),
                         {'a': uuid4(), 'b': uuid4()})
            assert conn.scalar(text('SELECT count(*) FROM change_events')) == 4
            tx.rollback()
        with engine.begin() as conn:
            assert conn.scalar(text('SELECT count(*) FROM change_events')) == 2
            conn.execute(text("INSERT INTO groups VALUES (:a, 'third'), (:b, 'fourth')"),
                         {'a': uuid4(), 'b': uuid4()})
        with engine.connect() as conn:
            sequences = conn.execute(text('SELECT sequence FROM change_events ORDER BY sequence')).scalars().all()
            assert len(sequences) == 4 and sequences == sorted(set(sequences))
            assert sequences[2] > sequences[1] + 1  # Rolled-back allocations leave safe gaps.
            conn.rollback()
            cfg.attributes['connection'] = conn
            command.downgrade(cfg, 'base')
    finally:
        engine.dispose()
        with bootstrap.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        bootstrap.dispose()
