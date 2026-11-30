"""Atomic database change capture and audit logging."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

revision = '0004_integration'
down_revision = '0003_attachments'
branch_labels = None
depends_on = None
TABLES = ('users', 'groups', 'user_groups', 'service_accounts', 'spaces', 'pages',
          'space_permissions', 'page_restrictions', 'attachments')


def upgrade():
    op.create_table('change_events',
        sa.Column('sequence', sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column('event_type', sa.String(80), nullable=False),
        sa.Column('resource_type', sa.String(30), nullable=False),
        sa.Column('resource_id', UUID(as_uuid=True), nullable=False),
        sa.Column('payload', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('audit_logs',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('actor_user_id', UUID(as_uuid=True), sa.ForeignKey('users.id')),
        sa.Column('actor_service_id', UUID(as_uuid=True), sa.ForeignKey('service_accounts.id')),
        sa.Column('action', sa.String(100), nullable=False),
        sa.Column('resource_type', sa.String(30), nullable=False),
        sa.Column('resource_id', UUID(as_uuid=True)),
        sa.Column('details', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_audit_logs_created_at', 'audit_logs', ['created_at'])
    op.execute('CREATE SEQUENCE integration_event_sequence AS bigint')
    op.execute('''CREATE FUNCTION capture_kb_change() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE row_data jsonb; rid uuid; kind text; action_name text; meta jsonb;
    BEGIN
      IF TG_OP = 'DELETE' THEN row_data := to_jsonb(OLD); ELSE row_data := to_jsonb(NEW); END IF;
      IF TG_OP = 'UPDATE' AND to_jsonb(OLD) = row_data THEN RETURN NEW; END IF;
      kind := CASE TG_TABLE_NAME WHEN 'pages' THEN 'page' WHEN 'attachments' THEN 'attachment'
        WHEN 'spaces' THEN 'space' WHEN 'users' THEN 'user' WHEN 'groups' THEN 'group'
        WHEN 'user_groups' THEN 'user' WHEN 'space_permissions' THEN 'space'
        WHEN 'page_restrictions' THEN 'page' ELSE 'service_account' END;
      rid := COALESCE(row_data->>'id', row_data->>'user_id', row_data->>'space_id', row_data->>'page_id')::uuid;
      action_name := kind || '.' || lower(TG_OP);
      IF TG_OP = 'UPDATE' AND row_data->>'deleted_at' IS NOT NULL AND to_jsonb(OLD)->>'deleted_at' IS NULL THEN
        action_name := kind || '.delete';
      END IF;
      IF TG_TABLE_NAME IN ('user_groups','space_permissions','page_restrictions') THEN
        action_name := kind || '.permissions_changed';
      END IF;
      -- Explicit allowlist: never serialize passwords, tokens, titles, content or object keys.
      meta := jsonb_strip_nulls(jsonb_build_object('space_id',row_data->'space_id',
        'page_id',row_data->'page_id','group_id',row_data->'group_id',
        'version',row_data->'version','is_active',row_data->'is_active',
        'role',row_data->'role','access_mode',row_data->'access_mode',
        'restriction_enabled',row_data->'restriction_enabled','deleted_at',row_data->'deleted_at'));
      -- Lock BEFORE allocation; held through commit. Sequence gaps on rollback are safe.
      PERFORM pg_advisory_xact_lock(42005001);
      INSERT INTO change_events VALUES(nextval('integration_event_sequence'),action_name,kind,rid,meta,clock_timestamp());
      INSERT INTO audit_logs VALUES(gen_random_uuid(),
        NULLIF(current_setting('mock_kb.actor_user',true),'')::uuid,
        NULLIF(current_setting('mock_kb.actor_service',true),'')::uuid,
        action_name,kind,rid,meta,clock_timestamp());
      IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
    END; $$''')
    for table in TABLES:
        op.execute(f'CREATE TRIGGER capture_change AFTER INSERT OR UPDATE OR DELETE ON {table} '
                   'FOR EACH ROW EXECUTE FUNCTION capture_kb_change()')


def downgrade():
    for table in TABLES:
        op.execute(f'DROP TRIGGER capture_change ON {table}')
    op.execute('DROP FUNCTION capture_kb_change()')
    op.execute('DROP SEQUENCE integration_event_sequence')
    op.drop_index('ix_audit_logs_created_at', table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_table('change_events')
