"""
TrueNAS Connect remote access

Revision ID: 5d1c7e90a3b4
Revises: 9cf9a6ba05c8
Create Date: 2026-12-24 14:00:00.000000+00:00

"""

from alembic import op
import sqlalchemy as sa

revision = "5d1c7e90a3b4"
down_revision = "9cf9a6ba05c8"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("truenas_connect", schema=None) as batch_op:
        batch_op.add_column(sa.Column("remote_access_enabled", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("kill_switch_engaged", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("system_private_key", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("system_public_key", sa.String(length=255), nullable=True))

    op.create_table(
        "truenas_connect_enrolled_key",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("uid", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_truenas_connect_enrolled_key")),
        sa.UniqueConstraint("key_id", name=op.f("uq_truenas_connect_enrolled_key_key_id")),
        sqlite_autoincrement=True,
    )


def downgrade():
    pass
