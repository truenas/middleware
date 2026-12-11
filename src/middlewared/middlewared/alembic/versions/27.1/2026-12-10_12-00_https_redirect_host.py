"""HTTPS redirect host

Revision ID: 7e1f4a2c9b35
Revises: 3f2a8c1d9e47
Create Date: 2026-12-10 12:00:00.000000+00:00

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "7e1f4a2c9b35"
down_revision = "3f2a8c1d9e47"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("system_settings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("stg_guihttpsredirect_host", sa.String(length=253), nullable=True))


def downgrade():
    with op.batch_alter_table("system_settings", schema=None) as batch_op:
        batch_op.drop_column("stg_guihttpsredirect_host")
