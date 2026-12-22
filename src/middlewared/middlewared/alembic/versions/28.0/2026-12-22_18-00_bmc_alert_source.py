"""Combine the alert sources that need the BMC

Revision ID: b3c1f0a7d942
Revises: 2c450b63cada
Create Date: 2026-12-22 18:00:00.000000+00:00

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'b3c1f0a7d942'
down_revision = '2c450b63cada'
branch_labels = None
depends_on = None


def upgrade():
    # An alert whose source does not exist is dropped when middleware starts. It would then come back as a new alert,
    # with a new e-mail and a new support ticket.
    op.execute(
        "UPDATE system_alert SET source = 'BMC' "
        "WHERE source IN ('IPMISEL', 'Psu', 'Sensors', 'TrueNASMiniBMC')"
    )
    # The key of this alert was all of its arguments and is now only the name of the PSU
    op.execute(
        "UPDATE system_alert SET key = json_array(json_extract(args, '$.psu')) "
        "WHERE klass = 'PowerSupply' AND json_valid(args)"
    )


def downgrade():
    pass
