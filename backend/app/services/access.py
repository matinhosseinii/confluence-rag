"""One current-state access query for pages, including future attachment checks."""
from sqlalchemy import select, exists, or_, and_, true
from app.db.models import Space, Page, SpacePermission, PageRestriction, UserGroup, Role, AccessMode


def memberships(user):
    return select(UserGroup.group_id).where(UserGroup.user_id == user.id)


def space_access(user):
    if user.role == Role.admin:
        return true()
    return or_(Space.access_mode == AccessMode.all_authenticated,
               and_(Space.access_mode == AccessMode.restricted,
                    exists(select(SpacePermission.space_id).where(
                        SpacePermission.space_id == Space.id,
                        SpacePermission.group_id.in_(memberships(user))))))


def page_gate(user):
    if user.role == Role.admin:
        return true()
    return or_(Page.restriction_enabled.is_(False), exists(select(PageRestriction.page_id).where(
        PageRestriction.page_id == Page.id,
        PageRestriction.group_id.in_(memberships(user)))))


def visible_pages(user):
    # Only enter a child through a visible parent: OR within each allowlist,
    # AND across every ancestor and the containing space. Deleted ancestors
    # cut off traversal even for administrators. UNION is cycle-safe.
    visible = select(Page.id).join(Space, Space.id == Page.space_id).where(
        Page.parent_id.is_(None), Page.deleted_at.is_(None),
        space_access(user), page_gate(user)).cte('visible_pages', recursive=True)
    visible = visible.union(select(Page.id).join(visible, Page.parent_id == visible.c.id).where(
        Page.deleted_at.is_(None), page_gate(user)))
    return select(visible.c.id)
