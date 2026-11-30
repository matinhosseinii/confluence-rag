import hmac
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session as DB
from app.core.config import get_settings
from app.core.security import token_hash, csrf_token
from app.db.session import get_db
from app.db.models import Session, User, Role, ServiceAccount, now

COOKIE = 'mock_kb_session'
SAFE = {'GET', 'HEAD', 'OPTIONS'}


def fail(status, code, message):
    raise HTTPException(status, detail={'code': code, 'message': message})


def check_origin(request: Request):
    # Mandatory for login too: prevents login CSRF without a pre-login session.
    if request.headers.get('origin') not in get_settings().trusted_origins:
        fail(403, 'csrf_failed', 'Trusted Origin required')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        fail(403, 'csrf_failed', 'Cross-site request rejected')


def current_session(request: Request, db: DB = Depends(get_db)):
    raw = request.cookies.get(COOKIE, '')
    if not raw or len(raw) > 256:
        fail(401, 'unauthenticated', 'Authentication required')
    session = db.scalar(select(Session).where(Session.token_hash == token_hash(raw)))
    if session is None or session.revoked_at is not None or session.expires_at <= now():
        fail(401, 'unauthenticated', 'Authentication required')
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        fail(401, 'unauthenticated', 'Authentication required')
    if request.method not in SAFE:
        check_origin(request)
        supplied = request.headers.get('x-csrf-token', '')
        if not hmac.compare_digest(supplied.encode(), csrf_token(raw).encode()):
            fail(403, 'csrf_failed', 'Invalid CSRF token')
    db.execute(text("SELECT set_config('mock_kb.actor_user', :actor, true)"), {'actor': str(user.id)})
    return session, user


def current_user(auth=Depends(current_session)):
    return auth[1]


def require_admin(user=Depends(current_user)):
    if user.role != Role.admin:
        fail(403, 'forbidden', 'Administrator required')
    return user


def authenticate_service(request: Request, db: DB):
    header = request.headers.get('authorization', '')
    scheme, _, token = header.partition(' ')
    if scheme.lower() != 'bearer' or not token or len(token) > 256:
        fail(401, 'unauthenticated', 'Service authentication required')
    account = db.scalar(select(ServiceAccount).where(
        ServiceAccount.token_hash == token_hash(token), ServiceAccount.is_active.is_(True)))
    if account is None:
        fail(401, 'unauthenticated', 'Service authentication required')
    return account


def require_service(request: Request, db: DB = Depends(get_db)):
    if request.method not in SAFE:
        fail(403, 'forbidden', 'Service credentials are read-only')
    return authenticate_service(request, db)


def require_permission_service(request: Request, db: DB = Depends(get_db)):
    # POST is a read-only batch query, never a human mutation capability.
    return authenticate_service(request, db)
