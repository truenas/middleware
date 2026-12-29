"""Move the reporting settings and exporters to the metrics service

Revision ID: 3e8d61f7a2b9
Revises: 7be1c4a90d52
Create Date: 2026-12-29 21:00:00.000000+00:00

"""
import json
import logging

from alembic import op
from sqlalchemy import text

from middlewared.utils.pwenc import encrypt

revision = '3e8d61f7a2b9'
down_revision = '7be1c4a90d52'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def upgrade():
    conn = op.get_bind()
    # `reporting.update` had no highest value, and `metrics.config` cannot be read with a value outside of its limits
    conn.execute(text(
        'UPDATE metrics SET keep_fine_days = min(max(tier0_days, 1), 30), '
        'keep_5m_days = min(max(tier1_days, 7), 365) '
        'FROM (SELECT tier0_days, tier1_days FROM reporting ORDER BY id LIMIT 1)'
    ))
    for exporter in conn.execute(text('SELECT * FROM reporting_exporters ORDER BY id')).mappings().all():
        # The metrics service does not start when the settings of an exporter are not valid
        try:
            attributes = json.loads(exporter['attributes'])
            attributes = {
                'type': 'GRAPHITE',
                'host': one_line(attributes['destination_ip']),
                'port': int(attributes['destination_port']),
                'prefix': one_line(attributes['prefix']),
                'namespace': one_line(attributes['namespace']),
            }
            if not attributes['host'] or not attributes['namespace'] or not 1 <= attributes['port'] <= 65535:
                raise ValueError('A setting is not valid')
        except (AttributeError, KeyError, TypeError, ValueError):
            logger.warning('Unable to move the reporting exporter %r', exporter['name'], exc_info=True)
            continue

        conn.execute(
            text(
                'INSERT INTO metrics_exporters (id, name, enabled, interval, collectors, attributes) '
                "VALUES (:id, :name, :enabled, 60, '[]', :attributes)"
            ),
            {
                'id': exporter['id'],
                # The name could be empty before
                'name': exporter['name'] or f'graphite {exporter["id"]}',
                'enabled': exporter['enabled'],
                'attributes': encrypt(json.dumps(attributes)),
            },
        )

    op.drop_table('reporting_exporters')
    op.drop_table('reporting')


def one_line(value):
    """Replace the line breaks, because a setting of `metrics.exporters` cannot have one."""
    return ' '.join(value.splitlines())


def downgrade():
    pass
