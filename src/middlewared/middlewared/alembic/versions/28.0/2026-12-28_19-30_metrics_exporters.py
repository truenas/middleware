"""Add the metrics exporters

Revision ID: 7be1c4a90d52
Revises: 5d2f0c8b7e14
Create Date: 2026-12-28 19:30:00.000000+00:00

"""
from alembic import op
import sqlalchemy as sa

revision = '7be1c4a90d52'
down_revision = '5d2f0c8b7e14'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'metrics_exporters',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('interval', sa.Integer(), nullable=False),
        sa.Column('collectors', sa.TEXT(), nullable=False),
        sa.Column('attributes', sa.TEXT(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_metrics_exporters')),
        sqlite_autoincrement=True,
    )


def downgrade():
    pass
