"""Spaces, immutable page hierarchy, and group allowlists."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = '0002_knowledge'
down_revision = '0001_auth'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('spaces',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('key', sa.String(50), nullable=False, unique=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('description', sa.Text()),
        sa.Column('access_mode', sa.Enum('private', 'all_authenticated', 'restricted', name='space_access_mode'), nullable=False, server_default='private'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('pages',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('space_id', UUID(as_uuid=True), sa.ForeignKey('spaces.id'), nullable=False),
        sa.Column('parent_id', UUID(as_uuid=True)),
        sa.Column('title', sa.String(300), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('author_id', UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('restriction_enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('id', 'space_id', name='uq_pages_id_space'),
        sa.ForeignKeyConstraint(['parent_id', 'space_id'], ['pages.id', 'pages.space_id'], name='fk_pages_parent_space'),
        sa.CheckConstraint('version >= 1', name='ck_pages_version'),
        sa.CheckConstraint('parent_id IS NULL OR parent_id <> id', name='ck_pages_not_self'))
    op.create_index('ix_pages_space_parent', 'pages', ['space_id', 'parent_id'])
    op.create_table('space_permissions',
        sa.Column('space_id', UUID(as_uuid=True), sa.ForeignKey('spaces.id'), primary_key=True),
        sa.Column('group_id', UUID(as_uuid=True), sa.ForeignKey('groups.id'), primary_key=True))
    op.create_table('page_restrictions',
        sa.Column('page_id', UUID(as_uuid=True), sa.ForeignKey('pages.id'), primary_key=True),
        sa.Column('group_id', UUID(as_uuid=True), sa.ForeignKey('groups.id'), primary_key=True))
    # Immutable parent/space eliminates update races that could introduce cycles.
    # AFTER INSERT sees all rows of a multi-row insert; UNION bounds traversal.
    op.execute('''CREATE FUNCTION enforce_page_hierarchy() RETURNS trigger
    LANGUAGE plpgsql AS $$ BEGIN
      IF TG_OP = 'UPDATE' THEN
        IF NEW.parent_id IS DISTINCT FROM OLD.parent_id OR NEW.space_id <> OLD.space_id THEN
          RAISE EXCEPTION 'Page movement is forbidden' USING ERRCODE = '23514';
        END IF;
      ELSE
        IF EXISTS (WITH RECURSIVE ancestors(id, parent_id) AS (
          SELECT id, parent_id FROM pages WHERE id = NEW.parent_id
          UNION
          SELECT p.id, p.parent_id FROM pages p JOIN ancestors a ON p.id = a.parent_id
        ) SELECT 1 FROM ancestors WHERE id = NEW.id) THEN
          RAISE EXCEPTION 'Page cycle is forbidden' USING ERRCODE = '23514';
        END IF;
      END IF;
      RETURN NEW;
    END; $$''')
    op.execute('''CREATE TRIGGER page_hierarchy_guard AFTER INSERT OR UPDATE OF parent_id, space_id
                  ON pages FOR EACH ROW EXECUTE FUNCTION enforce_page_hierarchy()''')


def downgrade():
    op.drop_table('page_restrictions')
    op.drop_table('space_permissions')
    op.drop_table('pages')
    op.execute('DROP FUNCTION enforce_page_hierarchy()')
    op.drop_table('spaces')
    sa.Enum(name='space_access_mode').drop(op.get_bind())
