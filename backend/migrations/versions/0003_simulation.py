"""Persist scoped simulation configurations, controls and timestamped readings."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0003_simulation'
down_revision = '0002_graph_materialization'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('simulation_runs',
                    sa.Column('id', sa.String(36), primary_key=True),
                    sa.Column('workspace_id', sa.String(36), nullable=False),
                    sa.Column('version_id', sa.String(36), nullable=False),
                    sa.Column('snapshot_digest', sa.String(64), nullable=False),
                    sa.Column('seed', sa.Integer(), nullable=False),
                    sa.Column('interval_seconds', sa.Integer(), nullable=False),
                    sa.Column('boundary', sa.String(12), nullable=False),
                    sa.Column('status', sa.String(12), nullable=False),
                    sa.Column('tick', sa.Integer(), nullable=False),
                    sa.Column('revision', sa.Integer(), nullable=False),
                    sa.Column('overrides', JSONB(), nullable=False),
                    sa.Column('next_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('last_batch_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.UniqueConstraint('workspace_id', 'version_id', 'id', name='uq_simulation_run_scope'),
                    sa.ForeignKeyConstraint(['workspace_id', 'version_id'], ['graph_materializations.workspace_id', 'graph_materializations.version_id']),
                    sa.CheckConstraint("status IN ('running', 'paused')"),
                    sa.CheckConstraint("boundary IN ('exclusive', 'inclusive')"),
                    sa.CheckConstraint('interval_seconds BETWEEN 1 AND 3600 AND tick >= 0 AND revision > 0'),
                    sa.CheckConstraint('seed BETWEEN -2147483648 AND 2147483647'))
    op.create_index('ix_simulation_runs_scope', 'simulation_runs', ['workspace_id', 'version_id', 'created_at'])
    op.create_table('simulation_sensors',
                    sa.Column('run_id', sa.String(36), primary_key=True),
                    sa.Column('sensor_id', sa.String(512), primary_key=True),
                    sa.Column('workspace_id', sa.String(36), nullable=False),
                    sa.Column('version_id', sa.String(36), nullable=False),
                    sa.Column('entity_id', sa.String(36), nullable=False),
                    sa.Column('properties', JSONB(), nullable=False),
                    sa.Column('sources', JSONB(), nullable=False),
                    sa.ForeignKeyConstraint(['workspace_id', 'version_id', 'run_id'], ['simulation_runs.workspace_id', 'simulation_runs.version_id', 'simulation_runs.id']),
                    sa.UniqueConstraint('workspace_id', 'version_id', 'run_id', 'sensor_id', name='uq_simulation_sensor_scope'))
    op.create_table('simulation_readings',
                    sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
                    sa.Column('workspace_id', sa.String(36), nullable=False),
                    sa.Column('version_id', sa.String(36), nullable=False),
                    sa.Column('run_id', sa.String(36), nullable=False),
                    sa.Column('sensor_id', sa.String(512), nullable=False),
                    sa.Column('value', sa.Numeric(30, 10), nullable=True),
                    sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('quality', sa.String(20), nullable=False),
                    sa.Column('detail', sa.String(80), nullable=True),
                    sa.Column('is_simulated', sa.Boolean(), nullable=False),
                    sa.ForeignKeyConstraint(['workspace_id', 'version_id', 'run_id', 'sensor_id'], ['simulation_sensors.workspace_id', 'simulation_sensors.version_id', 'simulation_sensors.run_id', 'simulation_sensors.sensor_id']),
                    sa.CheckConstraint("quality IN ('good', 'missing', 'bad', 'config_missing', 'config_invalid')"),
                    sa.CheckConstraint("(quality = 'good' AND value IS NOT NULL) OR quality = 'bad' OR (quality IN ('missing', 'config_missing', 'config_invalid') AND value IS NULL)"),
                    sa.CheckConstraint('value IS NULL OR (value >= -1000000000000000000 AND value <= 1000000000000000000)'),
                    sa.CheckConstraint('is_simulated = true'))
    op.create_index('ix_simulation_readings_scope_time', 'simulation_readings', ['workspace_id', 'version_id', 'run_id', 'observed_at'])
    op.create_index('ix_simulation_readings_sensor_time', 'simulation_readings', ['workspace_id', 'version_id', 'run_id', 'sensor_id', 'observed_at', 'id'])


def downgrade():
    op.drop_table('simulation_readings')
    op.drop_table('simulation_sensors')
    op.drop_table('simulation_runs')
