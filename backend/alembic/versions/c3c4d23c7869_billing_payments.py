"""billing payments

Revision ID: c3c4d23c7869
Revises: 7d30c29c2569
Create Date: 2026-12-10 15:30:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'c3c4d23c7869'
down_revision = '7d30c29c2569'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'billing_payments',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('operator_id', sa.String(length=36), nullable=False),
        sa.Column('order_id', sa.String(length=100), nullable=False),
        sa.Column('payment_id', sa.String(length=100), nullable=True),
        sa.Column('plan_tier', sa.Enum('TRIAL', 'STARTER', 'GROWTH', 'ENTERPRISE', name='plantier', native_enum=False, length=64), nullable=False),
        sa.Column('amount_paise', sa.Integer(), nullable=False),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('status', sa.Enum('CREATED', 'CAPTURED', 'FAILED', name='paymentstatus', native_enum=False, length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['operator_id'], ['operators.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_billing_payments_operator_id'), 'billing_payments', ['operator_id'], unique=False)
    op.create_index(op.f('ix_billing_payments_order_id'), 'billing_payments', ['order_id'], unique=True)
    op.create_index(op.f('ix_billing_payments_payment_id'), 'billing_payments', ['payment_id'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_billing_payments_payment_id'), table_name='billing_payments')
    op.drop_index(op.f('ix_billing_payments_order_id'), table_name='billing_payments')
    op.drop_index(op.f('ix_billing_payments_operator_id'), table_name='billing_payments')
    op.drop_table('billing_payments')
