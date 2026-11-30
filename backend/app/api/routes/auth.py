from datetime import timedelta
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as DB
from app.api.auth_dependencies import COOKIE, check_origin, current_session, fail
from app.api.schemas import Login, MeOut, UserOut
from app.core.config import get_settings
from app.core.security import DUMMY_HASH, password_hasher, verify_password, new_token, token_hash, csrf_token
from app.db.models import User, Group, UserGroup, Session, now, AuditLog
from app.db.session import get_db

router = APIRouter(prefix='/auth', tags=['authentication'])


def user_data(db, user):
    groups = db.scalars(select(Group).join(UserGroup, UserGroup.group_id == Group.id)
                        .where(UserGroup.user_id == user.id).order_by(Group.name)).all()
    return dict(id=user.id, username=user.username, role=user.role,
                is_active=user.is_active, created_at=user.created_at, groups=groups)


@router.post('/login', response_model=MeOut)
def login(body: Login, request: Request, response: Response, db: DB = Depends(get_db)):
    check_origin(request)
    user = db.scalar(select(User).where(User.username == body.username))
    valid = verify_password(user.password_hash if user else DUMMY_HASH, body.password.get_secret_value())
    if not valid or user is None or not user.is_active:
        db.add(AuditLog(action='login.failed', resource_type='user', details={}))
        db.commit()
        fail(401, 'invalid_credentials', 'Invalid username or password')
    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = password_hasher.hash(body.password.get_secret_value())
    old = request.cookies.get(COOKIE)
    if old:
        existing = db.scalar(select(Session).where(Session.token_hash == token_hash(old)))
        if existing:
            existing.revoked_at = now()
    raw = new_token()
    settings = get_settings()
    db.add(Session(user_id=user.id, token_hash=token_hash(raw),
                   expires_at=now() + timedelta(seconds=settings.session_ttl_seconds)))
    db.commit()
    response.set_cookie(COOKIE, raw, max_age=settings.session_ttl_seconds,
                        httponly=True, secure=settings.session_cookie_secure,
                        samesite='strict', path='/api/v1')
    response.headers['Cache-Control'] = 'no-store'
    return dict(**user_data(db, user), csrf_token=csrf_token(raw))


@router.get('/me', response_model=MeOut)
def me(request: Request, response: Response, auth=Depends(current_session), db: DB = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return dict(**user_data(db, auth[1]), csrf_token=csrf_token(request.cookies[COOKIE]))


@router.post('/logout', status_code=204)
def logout(response: Response, auth=Depends(current_session), db: DB = Depends(get_db)):
    auth[0].revoked_at = now()
    db.commit()
    response.delete_cookie(COOKIE, path='/api/v1', secure=get_settings().session_cookie_secure,
                           httponly=True, samesite='strict')
    response.headers['Cache-Control'] = 'no-store'
