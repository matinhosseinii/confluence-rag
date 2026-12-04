"""Durable, transactionally populated webhook delivery outbox."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, ENUM

revision = '0005_webhook_outbox'
down_revision = '0004_integration'
branch_labels = None
depends_on = None


def upgrade():
    state = ENUM('pending', 'in_progress', 'succeeded', 'terminal',
                 name='webhook_delivery_state')
    state.create(op.get_bind())
    op.create_table(
        'webhook_outbox',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('change_sequence', sa.BigInteger(),
                  sa.ForeignKey('change_events.sequence', ondelete='RESTRICT'),
                  nullable=False, unique=True),
        sa.Column('event_created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('state', ENUM('pending', 'in_progress', 'succeeded', 'terminal',
                               name='webhook_delivery_state', create_type=False),
                  nullable=False, server_default='pending'),
        sa.Column('attempt_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('claim_token', UUID(as_uuid=True)),
        sa.Column('lease_expires_at', sa.DateTime(timezone=True)),
        sa.Column('last_error_category', sa.String(80)),
        sa.Column('delivered_at', sa.DateTime(timezone=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('attempt_count >= 0', name='ck_webhook_attempt_count'),
        sa.CheckConstraint("(state = 'in_progress') = (claim_token IS NOT NULL AND lease_expires_at IS NOT NULL)",
                           name='ck_webhook_claim_state'),
    )
    op.create_index('ix_webhook_outbox_state', 'webhook_outbox', ['state'])
    op.create_index('ix_webhook_outbox_next_attempt_at', 'webhook_outbox', ['next_attempt_at'])
    op.create_index('ix_webhook_outbox_lease_expires_at', 'webhook_outbox', ['lease_expires_at'])
    # Keep 0004's authoritative capture function untouched. This trigger runs
    # inside the same transaction immediately after each change-event insert.
    op.execute('''CREATE FUNCTION enqueue_webhook_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      INSERT INTO webhook_outbox(id,change_sequence,event_created_at,state,attempt_count,
        next_attempt_at,created_at)
      VALUES(gen_random_uuid(),NEW.sequence,NEW.created_at,'pending',0,NEW.created_at,NEW.created_at);
      RETURN NEW;
    END; $$''')
    op.execute('''CREATE TRIGGER enqueue_webhook_delivery
      AFTER INSERT ON change_events FOR EACH ROW EXECUTE FUNCTION enqueue_webhook_delivery()''')


def downgrade():
    op.execute('DROP TRIGGER enqueue_webhook_delivery ON change_events')
    op.execute('DROP FUNCTION enqueue_webhook_delivery()')
    op.drop_table('webhook_outbox')
    sa.Enum(name='webhook_delivery_state').drop(op.get_bind())
