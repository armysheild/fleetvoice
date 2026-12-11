"""call review operator time index

Revision ID: h8192a3b4c5d
Revises: g708192c4d5e
Create Date: 2026-12-12 04:25:00.000000

"""
from alembic import op

revision = 'h8192a3b4c5d'
down_revision = 'g708192c4d5e'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index('ix_call_reviews_operator_created_at', 'call_reviews', ['operator_id', 'created_at'])


def downgrade() -> None:
    op.drop_index('ix_call_reviews_operator_created_at', table_name='call_reviews')
