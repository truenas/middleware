"""Record whether the local administrator is set up

Revision ID: 3f2a8c1d9e47
Revises: 7c9f747412d6
Create Date: 2026-12-03 12:00:00.000000+00:00

"""
import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = '3f2a8c1d9e47'
down_revision = '7c9f747412d6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('system_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stg_local_administrator_set_up', sa.Boolean(), nullable=True))

    # An upgraded system already has its administrator. Only a factory database starts without one.
    if os.environ.get('TRUENAS_FACTORY_DATABASE') == '1':
        op.execute(text("UPDATE system_settings SET stg_local_administrator_set_up = 0"))
    else:
        op.execute(text("UPDATE system_settings SET stg_local_administrator_set_up = 1"))

    with op.batch_alter_table('system_settings', schema=None) as batch_op:
        batch_op.alter_column('stg_local_administrator_set_up', existing_type=sa.Boolean(), nullable=False)


def downgrade():
    pass
