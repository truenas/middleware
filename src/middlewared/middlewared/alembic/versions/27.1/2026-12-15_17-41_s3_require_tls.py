"""Add require_tls and tls_min_version to the S3 service

Revision ID: 7e0800238655
Revises: 3f2a8c1d9e47
Create Date: 2026-12-15 17:41:00.000000+00:00

"""
import json

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7e0800238655'
down_revision = '3f2a8c1d9e47'
branch_labels = None
depends_on = None


def upgrade():
    # An existing configuration keeps require_tls off so that an upgrade serves what it served.
    with op.batch_alter_table('services_truenas_s3', schema=None) as batch_op:
        batch_op.add_column(sa.Column('require_tls', sa.Boolean(), nullable=False, server_default='0'))
        batch_op.add_column(
            sa.Column('tls_min_version', sa.String(length=16), nullable=False, server_default='TLSv1.2')
        )

    connection = op.get_bind()

    # Pin tls to false on a stored listener without the key because the default is now true.
    for row_id, listeners in connection.execute(sa.text('SELECT id, listeners FROM services_truenas_s3')).fetchall():
        try:
            rows = json.loads(listeners or '[]')
        except ValueError:
            continue
        if not isinstance(rows, list) or all(not isinstance(row, dict) or 'tls' in row for row in rows):
            continue
        for row in rows:
            if isinstance(row, dict):
                row.setdefault('tls', False)
        connection.execute(
            sa.text('UPDATE services_truenas_s3 SET listeners = :listeners WHERE id = :id'),
            {'listeners': json.dumps(rows), 'id': row_id},
        )

    # The etc render at boot creates this row even where the S3 service was never set up.
    # A system with no listeners, bucket or access key takes the new default.
    in_use = connection.execute(sa.text(
        'SELECT EXISTS (SELECT 1 FROM truenas_s3_bucket) OR EXISTS (SELECT 1 FROM truenas_s3_accesskey)'
    )).scalar()
    if not in_use:
        connection.execute(sa.text("UPDATE services_truenas_s3 SET require_tls = 1 WHERE listeners = '[]'"))


def downgrade():
    with op.batch_alter_table('services_truenas_s3', schema=None) as batch_op:
        batch_op.drop_column('tls_min_version')
        batch_op.drop_column('require_tls')
