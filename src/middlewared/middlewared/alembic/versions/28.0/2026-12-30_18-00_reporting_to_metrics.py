"""Add the metrics service with the settings and exporters of reporting

Revision ID: c41f7d9e26ab
Revises: eb8147648c74
Create Date: 2026-12-30 18:00:00.000000+00:00

"""
from itertools import count
import json
import logging

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from middlewared.utils.pwenc import encrypt

revision = 'c41f7d9e26ab'
down_revision = 'eb8147648c74'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def upgrade():
    conn = op.get_bind()
    # SQLite keeps the new tables after an error, and the next try would fail because of them. So this comes first.
    exporters = convert_exporters(conn.execute(text('SELECT * FROM reporting_exporters ORDER BY id')).mappings().all())

    op.create_table(
        'metrics',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('keep_fine_days', sa.Integer(), nullable=False),
        sa.Column('keep_5m_days', sa.Integer(), nullable=False),
        sa.Column('keep_1h_days', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_metrics')),
        sqlite_autoincrement=True,
    )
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
    op.execute('INSERT INTO metrics (id, keep_fine_days, keep_5m_days, keep_1h_days) VALUES (1, 7, 30, 1825)')
    # `reporting.update` had no highest value, and `metrics.config` cannot be read with a value outside of its limits
    conn.execute(text(
        'UPDATE metrics SET keep_fine_days = min(max(tier0_days, 1), 30), '
        'keep_5m_days = min(max(tier1_days, 7), 365) '
        'FROM (SELECT tier0_days, tier1_days FROM reporting ORDER BY id LIMIT 1)'
    ))
    for exporter in exporters:
        conn.execute(
            text(
                'INSERT INTO metrics_exporters (id, name, enabled, interval, collectors, attributes) '
                "VALUES (:id, :name, :enabled, 60, '[]', :attributes)"
            ),
            exporter,
        )

    op.drop_table('reporting_exporters')
    op.drop_table('reporting')


def convert_exporters(rows):
    """Return the exporters of `reporting` as rows of `metrics_exporters`."""
    exporters = []
    names = {row['name'] for row in rows}
    for row in rows:
        # `metrics.exporters.query` leaves out an exporter whose settings are not valid
        try:
            attributes = json.loads(row['attributes'])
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
            logger.warning('Unable to move the reporting exporter %r', row['name'], exc_info=True)
            continue

        name = row['name']
        if not name:
            # The name could be empty before
            name = next(free for free in map('graphite {}'.format, count(row['id'])) if free not in names)
            names.add(name)
        exporters.append({
            'id': row['id'],
            'name': name,
            'enabled': row['enabled'],
            'attributes': encrypt(json.dumps(attributes)),
        })
    return exporters


def one_line(value):
    """Replace the line breaks, because a setting of `metrics.exporters` cannot have one."""
    return ' '.join(value.splitlines())


def downgrade():
    pass
