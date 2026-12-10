"""prepaid minute credits

Revision ID: g708192c4d5e
Revises: f60718293c4d
Create Date: 2026-12-10 17:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'g708192c4d5e'
down_revision = 'f60718293c4d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('operators', sa.Column('minute_credit_seconds', sa.Integer(), nullable=True))
    op.add_column('call_jobs', sa.Column('attempt_billed_seconds', sa.Integer(), nullable=True))
    op.add_column('call_jobs', sa.Column('billed_call_amounts', sa.JSON(), nullable=True))
    # Preserve existing self-serve entitlements as prepaid lifetime credits.
    op.execute("UPDATE operators SET minute_credit_seconds = monthly_minute_quota * 60 WHERE minute_credit_seconds IS NULL")
    op.execute("UPDATE operators SET minute_credit_seconds = 3000 WHERE minute_credit_seconds IS NULL")
    op.execute("UPDATE call_jobs SET attempt_billed_seconds = 0 WHERE attempt_billed_seconds IS NULL")
    op.execute("UPDATE call_jobs SET billed_call_amounts = '{}' WHERE billed_call_amounts IS NULL")
    with op.batch_alter_table('operators') as batch_op:
        batch_op.alter_column('minute_credit_seconds', existing_type=sa.Integer(), nullable=False)
    with op.batch_alter_table('call_jobs') as batch_op:
        batch_op.alter_column('attempt_billed_seconds', existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column('billed_call_amounts', existing_type=sa.JSON(), nullable=False)


def downgrade() -> None:
    op.drop_column('call_jobs', 'billed_call_amounts')
    op.drop_column('call_jobs', 'attempt_billed_seconds')
    op.drop_column('operators', 'minute_credit_seconds')
