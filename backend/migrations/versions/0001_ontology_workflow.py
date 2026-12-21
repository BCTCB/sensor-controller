"""Persist workspace-scoped ontology imports, reviews and immutable versions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0001_ontology_workflow'
down_revision = None
branch_labels = None
depends_on = None


def workspace_column():
    return sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspaces.id'), nullable=False)


def timestamp_column():
    return sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade():
    op.create_table('workspaces',
                    sa.Column('id', sa.String(36), primary_key=True),
                    sa.Column('name', sa.String(120), nullable=False),
                    sa.Column('token_digest', sa.String(64), nullable=False, unique=True),
                    sa.Column('next_version', sa.Integer(), nullable=False, server_default='1'), timestamp_column())
    op.create_table('import_batches',
                    sa.Column('id', sa.String(36), primary_key=True), workspace_column(),
                    sa.Column('filename', sa.String(200), nullable=False),
                    sa.Column('storage_key', sa.String(100), nullable=False),
                    sa.Column('source_digest', sa.String(64), nullable=False),
                    sa.Column('revision', sa.Integer(), nullable=False, server_default='1'),
                    sa.Column('mappings', JSONB(), nullable=False), sa.Column('parsed', JSONB(), nullable=False),
                    timestamp_column(), sa.UniqueConstraint('workspace_id', 'id'), sa.CheckConstraint('revision > 0'))
    op.create_index('ix_import_batches_workspace_id', 'import_batches', ['workspace_id'])
    op.create_table('drafts', sa.Column('id', sa.String(36), primary_key=True), workspace_column(),
                    sa.Column('import_id', sa.String(36), nullable=False),
                    sa.Column('revision', sa.Integer(), nullable=False, server_default='1'),
                    sa.Column('mapping_revision', sa.Integer(), nullable=False),
                    sa.Column('status', sa.String(20), nullable=False),
                    sa.Column('payload', JSONB(), nullable=False), sa.Column('resolutions', JSONB(), nullable=False),
                    sa.Column('approval', JSONB(), nullable=True), timestamp_column(),
                    sa.UniqueConstraint('workspace_id', 'id'),
                    sa.ForeignKeyConstraint(['workspace_id', 'import_id'], ['import_batches.workspace_id', 'import_batches.id']),
                    sa.CheckConstraint('revision > 0 AND mapping_revision > 0'),
                    sa.CheckConstraint("status IN ('draft', 'returned', 'approved', 'stale')"))
    op.create_index('ix_drafts_workspace_id', 'drafts', ['workspace_id'])
    op.create_index('ix_drafts_import_id', 'drafts', ['import_id'])
    op.create_table('draft_events', sa.Column('id', sa.String(36), primary_key=True), workspace_column(),
                    sa.Column('import_id', sa.String(36), nullable=True),
                    sa.Column('draft_id', sa.String(36), nullable=True),
                    sa.Column('action', sa.String(40), nullable=False),
                    sa.Column('details', JSONB(), nullable=False), timestamp_column(),
                    sa.ForeignKeyConstraint(['workspace_id', 'import_id'], ['import_batches.workspace_id', 'import_batches.id']),
                    sa.ForeignKeyConstraint(['workspace_id', 'draft_id'], ['drafts.workspace_id', 'drafts.id']))
    op.create_index('ix_draft_events_workspace_id', 'draft_events', ['workspace_id'])
    op.create_index('ix_draft_events_draft_id', 'draft_events', ['draft_id'])
    op.create_table('published_versions', sa.Column('id', sa.String(36), primary_key=True), workspace_column(),
                    sa.Column('draft_id', sa.String(36), nullable=False),
                    sa.Column('number', sa.Integer(), nullable=False),
                    sa.Column('digest', sa.String(64), nullable=False),
                    sa.Column('snapshot', JSONB(), nullable=False), timestamp_column(),
                    sa.UniqueConstraint('workspace_id', 'number'), sa.CheckConstraint('number > 0'),
                    sa.ForeignKeyConstraint(['workspace_id', 'draft_id'], ['drafts.workspace_id', 'drafts.id']))
    op.create_index('ix_published_versions_workspace_id', 'published_versions', ['workspace_id'])
    op.execute("""
        CREATE FUNCTION reject_immutable_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable record' USING ERRCODE = '23514';
        END;
        $$;
    """)
    for table in ('published_versions', 'draft_events'):
        op.execute(f'CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} '
                   'FOR EACH ROW EXECUTE FUNCTION reject_immutable_change()')
        op.execute(f'CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} '
                   'FOR EACH STATEMENT EXECUTE FUNCTION reject_immutable_change()')


def downgrade():
    for table in ('published_versions', 'draft_events', 'drafts', 'import_batches', 'workspaces'):
        op.drop_table(table)
    op.execute('DROP FUNCTION reject_immutable_change()')
