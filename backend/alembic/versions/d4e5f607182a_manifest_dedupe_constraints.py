"""manifest dedupe constraints

Revision ID: d4e5f607182a
Revises: c3c4d23c7869
Create Date: 2026-12-10 15:50:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'd4e5f607182a'
down_revision = 'c3c4d23c7869'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("UPDATE trips SET external_trip_code = NULL WHERE external_trip_code = ''")
    # Make the column nullable before using NULL as the detached duplicate marker.
    with op.batch_alter_table('trips') as batch_op:
        batch_op.alter_column('external_trip_code', existing_type=sa.String(length=100), nullable=True)

    # Existing deployments may already contain duplicates created before this
    # constraint existed. Preserve all trip rows, but detach duplicate external
    # codes after the first row so the unique index can be created.
    seen_trips = set()
    duplicate_trip_ids = []
    rows = bind.execute(sa.text(
        "SELECT id, operator_id, external_trip_code FROM trips "
        "WHERE external_trip_code IS NOT NULL ORDER BY operator_id, external_trip_code, id"
    )).mappings()
    for row in rows:
        key = (row["operator_id"], row["external_trip_code"])
        if key in seen_trips:
            duplicate_trip_ids.append(row["id"])
        else:
            seen_trips.add(key)
    for trip_id in duplicate_trip_ids:
        bind.execute(sa.text("UPDATE trips SET external_trip_code = NULL WHERE id = :id"), {"id": trip_id})

    # Duplicate passenger jobs are erroneous spam artifacts. Keep the first job
    # and remove later duplicates plus their duplicate-review rows so the
    # invariant can be enforced going forward.
    seen_jobs = set()
    duplicate_job_ids = []
    rows = bind.execute(sa.text(
        "SELECT id, trip_id, passenger_phone FROM call_jobs ORDER BY trip_id, passenger_phone, id"
    )).mappings()
    for row in rows:
        key = (row["trip_id"], row["passenger_phone"])
        if key in seen_jobs:
            duplicate_job_ids.append(row["id"])
        else:
            seen_jobs.add(key)
    for job_id in duplicate_job_ids:
        bind.execute(sa.text("DELETE FROM call_reviews WHERE call_job_id = :id"), {"id": job_id})
        bind.execute(sa.text("DELETE FROM call_jobs WHERE id = :id"), {"id": job_id})

    with op.batch_alter_table('trips') as batch_op:
        batch_op.create_unique_constraint('uq_trip_operator_external', ['operator_id', 'external_trip_code'])
    with op.batch_alter_table('call_jobs') as batch_op:
        batch_op.create_unique_constraint('uq_calljob_trip_passenger', ['trip_id', 'passenger_phone'])


def downgrade() -> None:
    with op.batch_alter_table('call_jobs') as batch_op:
        batch_op.drop_constraint('uq_calljob_trip_passenger', type_='unique')
    with op.batch_alter_table('trips') as batch_op:
        batch_op.drop_constraint('uq_trip_operator_external', type_='unique')
        batch_op.alter_column('external_trip_code', existing_type=sa.String(length=100), nullable=False)
    op.execute("UPDATE trips SET external_trip_code = '' WHERE external_trip_code IS NULL")
