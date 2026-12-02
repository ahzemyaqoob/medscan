"""notification type password_reset (US-28)

Adds the e-mail type 'password_reset' (E5) to the CHECK rule of the table `notification`.
SQLite cannot change a CHECK rule in place, so Alembic's batch mode rebuilds the table
(copy data -> new table -> rename). Existing rows are kept.

Revision ID: c617d6062c68
Revises: bfeb0253e082
Create Date: 2026-11-02 00:42:00.774016

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = 'c617d6062c68'
down_revision = 'bfeb0253e082'
branch_labels = None
depends_on = None

OLD = "type IN ('result_ready', 'high_urgency_alert', 'doctor_approved', 'doctor_rejected')"
NEW = "type IN ('result_ready', 'high_urgency_alert', 'doctor_approved', 'doctor_rejected', 'password_reset')"


def upgrade():
    with op.batch_alter_table('notification', recreate='always') as batch_op:
        batch_op.drop_constraint(op.f('ck_notification_type'), type_='check')
        batch_op.create_check_constraint(op.f('ck_notification_type'), NEW)


def downgrade():
    op.execute("DELETE FROM notification WHERE type = 'password_reset'")
    with op.batch_alter_table('notification', recreate='always') as batch_op:
        batch_op.drop_constraint(op.f('ck_notification_type'), type_='check')
        batch_op.create_check_constraint(op.f('ck_notification_type'), OLD)
