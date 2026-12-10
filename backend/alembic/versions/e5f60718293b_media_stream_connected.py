"""media stream connected flag

Revision ID: e5f60718293b
Revises: d4e5f607182a
Create Date: 2026-12-10 16:05:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'e5f60718293b'
down_revision = 'd4e5f607182a'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('call_jobs', sa.Column('media_stream_connected', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column('call_jobs', 'media_stream_connected')
