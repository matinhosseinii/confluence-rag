"""Recovery and ownership faults only inside the existing disposable fixtures."""
from copy import deepcopy

import pytest
from sqlalchemy import select

from app.db.models import AuditLog, ChangeEvent, User
from app.seed import runner
from app.seed.dataset import identity
from test_attachments import pdf
from test_auth import PASSWORD
from test_seed import apply, seeded_tools


@pytest.mark.parametrize('corruption', ['inventory', 'pdf_hash', 'fingerprint', 'state'])
def test_inconsistent_ownership_refuses_apply_and_reset_without_mutation(seeded_tools, corruption):
    apply(seeded_tools)
    factory, store, _ = seeded_tools
    with factory() as db:
        manifest = db.get(AuditLog, identity('manifest', runner.VERSION))
        details = deepcopy(manifest.details)
        if corruption == 'inventory':
            details['inventory']['page'] = []
        elif corruption == 'pdf_hash':
            details['pdf_sha256'][str(identity('attachment', 'joint'))] = 'invalid'
        elif corruption == 'fingerprint':
            details['fingerprint'] = 'not-the-current-state'
        else:
            details['state'] = 'retired'
        manifest.details = details
        db.commit()
        before = runner.snapshot(db, runner.load(db))
        events = list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence)))
        hashes = {u.id: u.password_hash for u in db.scalars(select(User))}
    stored = dict(store.objects)
    for operation in [lambda: apply(seeded_tools), lambda: runner.reset(factory, runner.CONFIRM)]:
        with pytest.raises(runner.SeedError):
            operation()
        with factory() as db:
            assert runner.snapshot(db, runner.load(db)) == before
            assert list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence))) == events
            assert {u.id: u.password_hash for u in db.scalars(select(User))} == hashes
        assert store.objects == stored


def test_partial_seed_lost_put_ack_rolls_back_events_and_preserves_manual_user(seeded_tools, monkeypatch):
    factory, store, _ = seeded_tools
    with factory() as db:
        manual = db.scalar(select(User).where(User.username == 'admin'))
        manual_id, manual_hash = manual.id, manual.password_hash
        events = list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence)))
        audits = set(db.scalars(select(AuditLog.id)))
    original = store.put_object
    def lost_ack(*args, **kwargs):
        original(*args, **kwargs)
        if store.put_calls == 2:
            raise OSError('SENSITIVE remote key and credentials')
    with monkeypatch.context() as patch:
        patch.setattr(store, 'put_object', lost_ack)
        with pytest.raises(runner.SeedError) as exc:
            apply(seeded_tools)
        assert 'SENSITIVE' not in str(exc.value) and PASSWORD not in str(exc.value)
    assert store.objects == {}
    with factory() as db:
        assert not any(runner.load(db).values())
        assert list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence))) == events
        assert set(db.scalars(select(AuditLog.id))) == audits
        assert db.get(User, manual_id).password_hash == manual_hash
        assert db.get(User, manual_id).is_active
    assert 'Created 8' in apply(seeded_tools)
