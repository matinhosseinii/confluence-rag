from uuid import UUID
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, update, delete
from sqlalchemy.orm import Session as DB
from app.api.auth_dependencies import current_user, require_admin, fail
from app.api.routes.administration import commit
from app.api.schemas import MembershipInput
from app.api.knowledge_schemas import SpaceCreate, SpacePatch, SpaceOut, PageCreate, PagePatch, PageOut, Restrictions
from app.db.models import Space, Page, SpacePermission, PageRestriction, Group, Role, now, Attachment
from app.db.session import get_db
from app.services.access import space_access, visible_pages

router = APIRouter(tags=['knowledge'])


def hidden():
    fail(404, 'not_found', 'Resource not found')


def space_for(db, user, space_id, lock=False):
    query = select(Space).where(Space.id == space_id, space_access(user))
    if lock:
        query = query.with_for_update()
    obj = db.scalar(query.execution_options(populate_existing=True))
    if obj is None:
        hidden()
    return obj


def page_for(db, user, page_id, lock=False):
    # Serialize page writes and cascade/create races on the containing space.
    # Do not return any metadata until effective access has been checked.
    if lock:
        space_id = db.scalar(select(Page.space_id).where(Page.id == page_id))
        if space_id is None:
            hidden()
        space_for(db, user, space_id, lock=True)
    obj = db.scalar(select(Page).where(Page.id == page_id, Page.id.in_(visible_pages(user)))
                    .execution_options(populate_existing=True))
    if obj is None:
        hidden()
    return obj


def writer(user):
    if user.role not in (Role.admin, Role.editor):
        fail(403, 'forbidden', 'Editor required')


@router.get('/spaces', response_model=list[SpaceOut])
def spaces(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
           user=Depends(current_user), db: DB = Depends(get_db)):
    return db.scalars(select(Space).where(space_access(user)).order_by(Space.key)
                      .offset(offset).limit(limit)).all()


@router.post('/spaces', response_model=SpaceOut, status_code=201)
def create_space(body: SpaceCreate, user=Depends(require_admin), db: DB = Depends(get_db)):
    obj = Space(**body.model_dump())
    db.add(obj)
    commit(db)
    return obj


@router.get('/spaces/{space_id}', response_model=SpaceOut)
def get_space(space_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    return space_for(db, user, space_id)


@router.patch('/spaces/{space_id}', response_model=SpaceOut)
def patch_space(space_id: UUID, body: SpacePatch, user=Depends(require_admin), db: DB = Depends(get_db)):
    obj = space_for(db, user, space_id, lock=True)
    fields = body.model_dump(exclude_unset=True)
    if any(value is None for key, value in fields.items() if key != 'description'):
        fail(422, 'validation_error', 'Fields cannot be null')
    for key, value in fields.items():
        setattr(obj, key, value)
    commit(db)
    return obj


@router.get('/spaces/{space_id}/pages', response_model=list[PageOut])
def pages(space_id: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
          user=Depends(current_user), db: DB = Depends(get_db)):
    space_for(db, user, space_id)
    # All visible pages in the space; children endpoint selects direct children.
    return db.scalars(select(Page).where(Page.space_id == space_id, Page.id.in_(visible_pages(user)))
                      .order_by(Page.created_at, Page.id).offset(offset).limit(limit)).all()


@router.post('/spaces/{space_id}/pages', response_model=PageOut, status_code=201)
def create_page(space_id: UUID, body: PageCreate, user=Depends(current_user), db: DB = Depends(get_db)):
    space_for(db, user, space_id, lock=True)
    writer(user)
    if body.parent_id is not None:
        parent = page_for(db, user, body.parent_id)
        if parent.space_id != space_id:
            fail(422, 'invalid_parent', 'Parent must belong to the same space')
    obj = Page(space_id=space_id, author_id=user.id, **body.model_dump())
    db.add(obj)
    commit(db)
    return obj


@router.get('/pages/{page_id}', response_model=PageOut)
def get_page(page_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    return page_for(db, user, page_id)


@router.get('/pages/{page_id}/children', response_model=list[PageOut])
def children(page_id: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
             user=Depends(current_user), db: DB = Depends(get_db)):
    page_for(db, user, page_id)
    return db.scalars(select(Page).where(Page.parent_id == page_id, Page.id.in_(visible_pages(user)))
                      .order_by(Page.created_at, Page.id).offset(offset).limit(limit)).all()


@router.patch('/pages/{page_id}', response_model=PageOut)
def patch_page(page_id: UUID, body: PagePatch, user=Depends(current_user), db: DB = Depends(get_db)):
    page_for(db, user, page_id, lock=True)
    writer(user)
    fields = body.model_dump(exclude_unset=True, exclude={'expected_version'})
    if not fields or any(value is None for value in fields.values()):
        fail(422, 'validation_error', 'Supply title or content without nulls')
    result = db.execute(update(Page).where(Page.id == page_id, Page.deleted_at.is_(None),
                        Page.version == body.expected_version).values(
                            **fields, version=Page.version + 1, updated_at=now())
                        .returning(Page).execution_options(populate_existing=True)).scalar_one_or_none()
    if result is None:
        fail(409, 'version_conflict', 'Page version has changed')
    commit(db)
    return result


@router.delete('/pages/{page_id}', status_code=204)
def delete_page(page_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    page_for(db, user, page_id, lock=True)
    writer(user)
    descendants = select(Page.id).where(Page.id == page_id).cte('descendants', recursive=True)
    descendants = descendants.union(select(Page.id).join(descendants, Page.parent_id == descendants.c.id))
    timestamp = now()
    # Deleting a parent cascades to its whole subtree, including more restricted
    # descendants, without exposing those descendants in the response.
    db.execute(update(Page).where(Page.id.in_(select(descendants.c.id)), Page.deleted_at.is_(None))
               .values(deleted_at=timestamp, updated_at=timestamp, version=Page.version + 1)
               .execution_options(synchronize_session=False))
    db.execute(update(Attachment).where(Attachment.page_id.in_(select(descendants.c.id)),
               Attachment.deleted_at.is_(None)).values(deleted_at=timestamp)
               .execution_options(synchronize_session=False))
    commit(db)


def validated_groups(db, ids):
    ids = set(ids)
    found = set(db.scalars(select(Group.id).where(Group.id.in_(ids)).with_for_update()).all())
    if found != ids:
        fail(404, 'not_found', 'Group not found')
    return ids


def permissions(db, model, column, resource_id):
    return db.scalars(select(model.group_id).where(column == resource_id).order_by(model.group_id)).all()


@router.get('/spaces/{space_id}/permissions', response_model=MembershipInput)
def get_permissions(space_id: UUID, user=Depends(require_admin), db: DB = Depends(get_db)):
    space_for(db, user, space_id)
    return {'group_ids': permissions(db, SpacePermission, SpacePermission.space_id, space_id)}


@router.put('/spaces/{space_id}/permissions', response_model=MembershipInput)
def put_permissions(space_id: UUID, body: MembershipInput, user=Depends(require_admin), db: DB = Depends(get_db)):
    space_for(db, user, space_id, lock=True)
    ids = validated_groups(db, body.group_ids)
    db.execute(delete(SpacePermission).where(SpacePermission.space_id == space_id))
    db.add_all([SpacePermission(space_id=space_id, group_id=gid) for gid in ids])
    commit(db)
    return {'group_ids': sorted(ids)}


@router.get('/pages/{page_id}/restrictions', response_model=Restrictions)
def get_restrictions(page_id: UUID, user=Depends(require_admin), db: DB = Depends(get_db)):
    obj = page_for(db, user, page_id)
    return {'restriction_enabled': obj.restriction_enabled,
            'group_ids': permissions(db, PageRestriction, PageRestriction.page_id, page_id)}


@router.put('/pages/{page_id}/restrictions', response_model=Restrictions)
def put_restrictions(page_id: UUID, body: Restrictions, user=Depends(require_admin), db: DB = Depends(get_db)):
    obj = page_for(db, user, page_id, lock=True)
    ids = validated_groups(db, body.group_ids)
    db.execute(delete(PageRestriction).where(PageRestriction.page_id == page_id))
    db.add_all([PageRestriction(page_id=page_id, group_id=gid) for gid in ids])
    obj.restriction_enabled = body.restriction_enabled
    commit(db)
    return {'restriction_enabled': obj.restriction_enabled, 'group_ids': sorted(ids)}
