"""Clear the NT hash of accounts that are not SMB users

Revision ID: 9d4c1e7a5b28
Revises: 2b566aab4fb7
Create Date: 2026-12-28 12:00:00.000000+00:00

"""
from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = '9d4c1e7a5b28'
down_revision = '2b566aab4fb7'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(text("UPDATE account_bsdusers SET bsdusr_smbhash = '*' WHERE bsdusr_smb = 0"))


def downgrade():
    pass
