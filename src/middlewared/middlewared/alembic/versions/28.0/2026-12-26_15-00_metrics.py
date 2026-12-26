"""Add the metrics configuration

Revision ID: 5d2f0c8b7e14
Revises: 9cf9a6ba05c8
Create Date: 2026-12-26 15:00:00.000000+00:00

"""
from alembic import op
import sqlalchemy as sa

revision = '5d2f0c8b7e14'
down_revision = '9cf9a6ba05c8'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'metrics',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('keep_fine_days', sa.Integer(), nullable=False),
        sa.Column('keep_5m_days', sa.Integer(), nullable=False),
        sa.Column('keep_1h_days', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_metrics')),
        sqlite_autoincrement=True,
    )
    op.execute('INSERT INTO metrics (id, keep_fine_days, keep_5m_days, keep_1h_days) VALUES (1, 7, 30, 1825)')


def downgrade():
    pass
