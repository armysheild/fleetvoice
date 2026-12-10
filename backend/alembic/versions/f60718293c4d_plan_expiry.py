"""operator plan expiry

Revision ID: f60718293c4d
Revises: e5f60718293b
Create Date: 2026-12-10 16:20:00.000000

"""
from datetime import datetime, timedelta, timezone

from alembic import op
import sqlalchemy as sa

revision = 'f60718293c4d'
down_revision = 'e5f60718293b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('operators', sa.Column('plan_expires_at', sa.DateTime(timezone=True), nullable=True))
    operators = sa.table(
        'operators',
        sa.column('plan_tier', sa.String),
        sa.column('plan_expires_at', sa.DateTime(timezone=True)),
    )
    # Preserve access for any operators already on a paid tier when this migration
    # is deployed; the expiry clock starts at deployment time rather than
    # downgrading existing customers immediately.
    grace_until = datetime.now(timezone.utc) + timedelta(days=30)
    op.execute(
        operators.update()
        .where(operators.c.plan_tier != 'TRIAL')
        .values(plan_expires_at=grace_until)
    )


def downgrade() -> None:
    op.drop_column('operators', 'plan_expires_at')
