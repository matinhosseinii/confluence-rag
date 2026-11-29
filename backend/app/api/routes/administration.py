from uuid import UUID
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB
from app.api.auth_dependencies import require_admin, fail
from app.api.schemas import UserCreate, UserPatch, UserOut, GroupInput, GroupOut, MembershipInput
from app.api.routes.auth import user_data
from app.core.config import get_settings
from app.core.security import password_hasher
from app.db.models import User, Group, UserGroup, Session, now
from app.db.session import get_db

router = APIRouter(dependencies=[Depends(require_admin)], tags=['administration'])


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        fail(409, 'conflict', 'Unique name or related resource conflict')


def required(db, model, resource_id):
    obj = db.get(model, resource_id)
    if obj is None:
        fail(404, 'not_found', 'Resource not found')
    return obj


def hash_password(password):
    raw = password.get_secret_value()
    if len(raw) < get_settings().password_min_length:
        fail(422, 'validation_error', 'Password is shorter than configured minimum')
    return password_hasher.hash(raw)


@router.get('/users', response_model=list[UserOut])
def users(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: DB = Depends(get_db)):
    return [user_data(db, u) for u in db.scalars(select(User).order_by(User.username).offset(offset).limit(limit))]


@router.post('/users', response_model=UserOut, status_code=201)
def create_user(body: UserCreate, db: DB = Depends(get_db)):
    user = User(username=body.username, password_hash=hash_password(body.password),
                role=body.role, is_active=body.is_active)
    db.add(user)
    commit(db)
    return user_data(db, user)


@router.get('/users/{user_id}', response_model=UserOut)
def read_user(user_id: UUID, db: DB = Depends(get_db)):
    return user_data(db, required(db, User, user_id))


@router.patch('/users/{user_id}', response_model=UserOut)
def patch_user(user_id: UUID, body: UserPatch, db: DB = Depends(get_db)):
    user = required(db, User, user_id)
    fields = body.model_dump(exclude_unset=True)
    if any(v is None for v in fields.values()):
        fail(422, 'validation_error', 'Fields cannot be null')
    for name, value in fields.items():
        if name == 'password':
            user.password_hash = hash_password(body.password)
        else:
            setattr(user, name, value)
    if 'password' in fields or fields.get('is_active') is False:
        db.execute(update(Session).where(Session.user_id == user.id, Session.revoked_at.is_(None))
                   .values(revoked_at=now()))
    commit(db)
    return user_data(db, user)


@router.get('/groups', response_model=list[GroupOut])
def groups(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: DB = Depends(get_db)):
    return db.scalars(select(Group).order_by(Group.name).offset(offset).limit(limit)).all()


@router.post('/groups', response_model=GroupOut, status_code=201)
def create_group(body: GroupInput, db: DB = Depends(get_db)):
    group = Group(name=body.name)
    db.add(group)
    commit(db)
    return group


@router.patch('/groups/{group_id}', response_model=GroupOut)
def patch_group(group_id: UUID, body: GroupInput, db: DB = Depends(get_db)):
    group = required(db, Group, group_id)
    group.name = body.name
    commit(db)
    return group


@router.delete('/groups/{group_id}', status_code=204)
def delete_group(group_id: UUID, db: DB = Depends(get_db)):
    group = required(db, Group, group_id)
    db.execute(delete(UserGroup).where(UserGroup.group_id == group_id))
    db.delete(group)
    # Future permission FKs remain restrictive: conflicts roll back memberships too.
    commit(db)


@router.put('/users/{user_id}/groups', response_model=UserOut)
def replace_memberships(user_id: UUID, body: MembershipInput, db: DB = Depends(get_db)):
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        fail(404, 'not_found', 'Resource not found')
    ids = set(body.group_ids)
    found = set(db.scalars(select(Group.id).where(Group.id.in_(ids)).with_for_update()).all())
    if ids != found:
        fail(404, 'not_found', 'Group not found')
    db.execute(delete(UserGroup).where(UserGroup.user_id == user_id))
    db.add_all([UserGroup(user_id=user_id, group_id=g) for g in ids])
    commit(db)
    return user_data(db, user)
