"""Move users from the TrueNAS CLI shell to the TrueNAS Console shell

The TrueNAS CLI is removed, so user.shell_choices no longer offers /usr/bin/cli.

Revision ID: 6a4a924b9005
Revises: 0b4828d393fa
Create Date: 2026-12-11 17:41:51.000000+00:00

"""
from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision = '6a4a924b9005'
down_revision = '0b4828d393fa'
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().execute(text(
        "UPDATE account_bsdusers SET bsdusr_shell = '/usr/bin/cli_console' WHERE bsdusr_shell = '/usr/bin/cli'"
    ))


def downgrade():
    pass
