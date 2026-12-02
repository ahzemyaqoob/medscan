"""login_throttle table (SC-03, NFR-26, D117)

Failed logins per e-mail address: one row per address, keyed by the SHA-256 of the normalised e-mail.
A plain new table, so no table is rebuilt and existing data are untouched.

Revision ID: a4d7c9e15b02
Revises: e8b3a1f4c2d9
Create Date: 2026-11-20 15:40:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'a4d7c9e15b02'
down_revision = 'e8b3a1f4c2d9'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'login_throttle',
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('failures', sa.Integer(), nullable=False),
        sa.Column('window_started_at', sa.DateTime(), nullable=False),
        sa.Column('locked_until', sa.DateTime(), nullable=True),
        sa.CheckConstraint('failures >= 1', name=op.f('ck_login_throttle_failures')),
        sa.PrimaryKeyConstraint('key_hash', name=op.f('pk_login_throttle')),
    )


def downgrade():
    op.drop_table('login_throttle')
