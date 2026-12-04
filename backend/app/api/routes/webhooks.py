from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DB

from app.api.auth_dependencies import fail, require_admin
from app.db.models import AuditLog, WebhookDeliveryState, WebhookOutbox, now
from app.db.session import get_db

router = APIRouter(prefix='/webhooks', dependencies=[Depends(require_admin)],
                   tags=['webhook operations'])


@router.get('/status')
def webhook_status(db: DB = Depends(get_db)):
    counts = dict(db.execute(select(WebhookOutbox.state, func.count()).group_by(WebhookOutbox.state)).all())
    oldest = db.scalar(select(func.min(WebhookOutbox.created_at)).where(
        WebhookOutbox.state == WebhookDeliveryState.pending))
    attempts = db.execute(select(func.coalesce(func.sum(WebhookOutbox.attempt_count), 0),
                                 func.coalesce(func.max(WebhookOutbox.attempt_count), 0))).one()
    return {
        'pending': counts.get(WebhookDeliveryState.pending, 0),
        'in_progress': counts.get(WebhookDeliveryState.in_progress, 0),
        'succeeded': counts.get(WebhookDeliveryState.succeeded, 0),
        'retryable_failures': db.scalar(select(func.count()).where(
            WebhookOutbox.state == WebhookDeliveryState.pending,
            WebhookOutbox.last_error_category.is_not(None))),
        'terminal': counts.get(WebhookDeliveryState.terminal, 0),
        'oldest_pending_age_seconds': max(0, int((now() - oldest).total_seconds())) if oldest else None,
        'total_attempts': attempts[0],
        'maximum_attempts': attempts[1],
    }


@router.post('/{delivery_id}/retry', status_code=202)
def retry_terminal(delivery_id: UUID, admin=Depends(require_admin), db: DB = Depends(get_db)):
    result = db.execute(update(WebhookOutbox).where(
        WebhookOutbox.id == delivery_id,
        WebhookOutbox.state == WebhookDeliveryState.terminal).values(
            state=WebhookDeliveryState.pending, attempt_count=0, next_attempt_at=now(),
            claim_token=None, lease_expires_at=None, last_error_category=None,
            delivered_at=None).returning(WebhookOutbox.id)).scalar_one_or_none()
    if result is None:
        fail(409, 'not_retryable', 'Delivery is absent or not terminal')
    db.add(AuditLog(actor_user_id=admin.id, actor_service_id=None,
                    action='webhook.retry', resource_type='webhook_delivery',
                    resource_id=result, details={}))
    db.commit()
    return {'delivery_id': result, 'state': 'pending'}
