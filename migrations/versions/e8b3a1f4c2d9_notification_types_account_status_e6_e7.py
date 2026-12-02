"""notification types account_deactivated and account_reactivated (E6, E7)

Adds the two e-mail types to the CHECK rule of the table `notification` (step 5.9 revision, D111).
SQLite cannot change a CHECK rule in place, so Alembic's batch mode rebuilds the table
(copy data -> new table -> rename). Existing rows are kept.

Revision ID: e8b3a1f4c2d9
Revises: c617d6062c68
Create Date: 2026-11-20 03:10:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = 'e8b3a1f4c2d9'
down_revision = 'c617d6062c68'
branch_labels = None
depends_on = None

OLD = "type IN ('result_ready', 'high_urgency_alert', 'doctor_approved', 'doctor_rejected', 'password_reset')"
NEW = ("type IN ('result_ready', 'high_urgency_alert', 'doctor_approved', 'doctor_rejected', 'password_reset', "
       "'account_deactivated', 'account_reactivated')")


def upgrade():
    with op.batch_alter_table('notification', recreate='always') as batch_op:
        batch_op.drop_constraint(op.f('ck_notification_type'), type_='check')
        batch_op.create_check_constraint(op.f('ck_notification_type'), NEW)


def downgrade():
    op.execute("DELETE FROM notification WHERE type IN ('account_deactivated', 'account_reactivated')")
    with op.batch_alter_table('notification', recreate='always') as batch_op:
        batch_op.drop_constraint(op.f('ck_notification_type'), type_='check')
        batch_op.create_check_constraint(op.f('ck_notification_type'), OLD)
