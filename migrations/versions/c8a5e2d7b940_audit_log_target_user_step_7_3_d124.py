"""audit_log.target_user_id: which account an administrator acted on (step 7.3, D124)

The audit log of step 7.3 records the account actions *approved*, *rejected*, *deactivated* and *reactivated*.
A line "an administrator deactivated an account" is useless without the account, so the table gets one
column, target_user_id (foreign key to user, emptied when that user is deleted, like user_id and case_id).
SQLite cannot add a foreign key in place, so Alembic's batch mode rebuilds the table (existing rows are
kept; their new column is empty).

Revision ID: c8a5e2d7b940
Revises: b3f6a8d2c571
Create Date: 2026-11-21 02:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'c8a5e2d7b940'
down_revision = 'b3f6a8d2c571'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('audit_log', recreate='always') as batch_op:
        batch_op.add_column(sa.Column('target_user_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(op.f('fk_audit_log_target_user_id'), 'user', ['target_user_id'], ['id'],
                                    ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('audit_log', recreate='always') as batch_op:
        batch_op.drop_constraint(op.f('fk_audit_log_target_user_id'), type_='foreignkey')
        batch_op.drop_column('target_user_id')
