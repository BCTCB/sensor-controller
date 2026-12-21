"""Track graph materialization attempts and workspace query targets separately."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0002_graph_materialization'
down_revision = '0001_ontology_workflow'
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint('uq_published_version_scope', 'published_versions', ['workspace_id', 'id'])
    op.create_table('graph_materializations',
                    sa.Column('version_id', sa.String(36), primary_key=True),
                    sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspaces.id'), nullable=False),
                    sa.Column('snapshot_digest', sa.String(64), nullable=False),
                    sa.Column('status', sa.String(20), nullable=False),
                    sa.Column('attempts', sa.Integer(), nullable=False),
                    sa.Column('attempt_id', sa.String(36), nullable=True),
                    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('last_error', sa.String(40), nullable=True),
                    sa.Column('counts', JSONB(), nullable=False),
                    sa.UniqueConstraint('workspace_id', 'version_id', name='uq_graph_materialization_scope'),
                    sa.ForeignKeyConstraint(['workspace_id', 'version_id'], ['published_versions.workspace_id', 'published_versions.id']),
                    sa.CheckConstraint("status IN ('published', 'instantiating', 'succeeded', 'failed')"),
                    sa.CheckConstraint('attempts >= 0'))
    op.create_index('ix_graph_materializations_workspace_id', 'graph_materializations', ['workspace_id'])
    op.execute("INSERT INTO graph_materializations (version_id, workspace_id, snapshot_digest, status, attempts, counts) "
               "SELECT id, workspace_id, digest, 'published', 0, '{}'::jsonb FROM published_versions")
    op.create_table('query_targets',
                    sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspaces.id'), primary_key=True),
                    sa.Column('version_id', sa.String(36), nullable=False),
                    sa.Column('revision', sa.Integer(), nullable=False),
                    sa.Column('selected_at', sa.DateTime(timezone=True), nullable=False),
                    sa.ForeignKeyConstraint(['workspace_id', 'version_id'], ['graph_materializations.workspace_id', 'graph_materializations.version_id']),
                    sa.CheckConstraint('revision > 0'))


def downgrade():
    op.drop_table('query_targets')
    op.drop_table('graph_materializations')
    op.drop_constraint('uq_published_version_scope', 'published_versions', type_='unique')
