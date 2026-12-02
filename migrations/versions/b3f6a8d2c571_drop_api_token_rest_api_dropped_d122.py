"""drop api_token (the REST API was dropped, D120; table removed, D122)

The table was created by the first migration for the planned REST API (US-27, SC-14). The API is
future work, so nothing reads or writes the table. It is removed so that the database holds only
what the application uses. The downgrade recreates the table exactly as the first migration did.

Revision ID: b3f6a8d2c571
Revises: a4d7c9e15b02
Create Date: 2026-11-20 23:30:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'b3f6a8d2c571'
down_revision = 'a4d7c9e15b02'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_table('api_token')


def downgrade():
    op.create_table(
        'api_token',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('token_hash', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_api_token_user_id'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_api_token')),
        sa.UniqueConstraint('token_hash', name=op.f('uq_api_token_token_hash')),
    )
