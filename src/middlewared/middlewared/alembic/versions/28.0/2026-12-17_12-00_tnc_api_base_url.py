"""
TrueNAS Connect API base URL

Revision ID: e9b87ba451f8
Revises: b3c1f0a7d942
Create Date: 2026-12-17 12:00:00.000000+00:00

"""
from alembic import op
import sqlalchemy as sa

revision = 'e9b87ba451f8'
down_revision = 'b3c1f0a7d942'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('truenas_connect', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'api_base_url', sa.String(length=255), nullable=False, server_default='https://api.truenasconnect.net/',
        ))


def downgrade():
    pass
