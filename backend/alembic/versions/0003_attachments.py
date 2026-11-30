"""Private immutable PDF attachment metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = '0003_attachments'
down_revision = '0002_knowledge'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('attachments',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('page_id', UUID(as_uuid=True), sa.ForeignKey('pages.id'), nullable=False),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('object_key', sa.Text(), nullable=False, unique=True),
        sa.Column('content_type', sa.String(100), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('uploaded_by', UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint('size_bytes > 0', name='ck_attachments_size'))
    op.create_index('ix_attachments_page_id', 'attachments', ['page_id'])


def downgrade():
    op.drop_index('ix_attachments_page_id', table_name='attachments')
    op.drop_table('attachments')
