from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from uuid import uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, UniqueConstraint, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from backend.config import postgres_url


def new_id():
    return str(uuid4())


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


DOCUMENT = JSON().with_variant(JSONB, 'postgresql')


class Workspace(Base):
    __tablename__ = 'workspaces'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    next_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ImportBatch(Base):
    __tablename__ = 'import_batches'
    __table_args__ = (UniqueConstraint('workspace_id', 'id'), CheckConstraint('revision > 0'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    storage_key: Mapped[str] = mapped_column(String(100))
    source_digest: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    mappings: Mapped[dict] = mapped_column(DOCUMENT, default=dict)
    parsed: Mapped[dict] = mapped_column(DOCUMENT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Draft(Base):
    __tablename__ = 'drafts'
    __table_args__ = (
        UniqueConstraint('workspace_id', 'id'),
        ForeignKeyConstraint(['workspace_id', 'import_id'], ['import_batches.workspace_id', 'import_batches.id']),
        CheckConstraint('revision > 0 AND mapping_revision > 0'),
        CheckConstraint("status IN ('draft', 'returned', 'approved', 'stale')"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)
    import_id: Mapped[str] = mapped_column(String(36), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    mapping_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default='draft')
    payload: Mapped[dict] = mapped_column(DOCUMENT)
    resolutions: Mapped[dict] = mapped_column(DOCUMENT, default=dict)
    approval: Mapped[dict | None] = mapped_column(DOCUMENT, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DraftEvent(Base):
    __tablename__ = 'draft_events'
    __table_args__ = (
        ForeignKeyConstraint(['workspace_id', 'import_id'], ['import_batches.workspace_id', 'import_batches.id']),
        ForeignKeyConstraint(['workspace_id', 'draft_id'], ['drafts.workspace_id', 'drafts.id']),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)
    import_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    draft_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(DOCUMENT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PublishedVersion(Base):
    __tablename__ = 'published_versions'
    __table_args__ = (
        ForeignKeyConstraint(['workspace_id', 'draft_id'], ['drafts.workspace_id', 'drafts.id']),
        UniqueConstraint('workspace_id', 'number'), CheckConstraint('number > 0'),
        UniqueConstraint('workspace_id', 'id', name='uq_published_version_scope'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)
    draft_id: Mapped[str] = mapped_column(String(36))
    number: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(DOCUMENT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GraphMaterialization(Base):
    __tablename__ = 'graph_materializations'
    __table_args__ = (
        UniqueConstraint('workspace_id', 'version_id', name='uq_graph_materialization_scope'),
        ForeignKeyConstraint(['workspace_id', 'version_id'], ['published_versions.workspace_id', 'published_versions.id']),
        CheckConstraint("status IN ('published', 'instantiating', 'succeeded', 'failed')"),
        CheckConstraint('attempts >= 0'),
    )
    version_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), index=True)
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default='published')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    attempt_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(40), nullable=True)
    counts: Mapped[dict] = mapped_column(DOCUMENT, default=dict)


class QueryTarget(Base):
    __tablename__ = 'query_targets'
    __table_args__ = (
        ForeignKeyConstraint(['workspace_id', 'version_id'], ['graph_materializations.workspace_id', 'graph_materializations.version_id']),
        CheckConstraint('revision > 0'),
    )
    workspace_id: Mapped[str] = mapped_column(ForeignKey('workspaces.id'), primary_key=True)
    version_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    selected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SimulationRun(Base):
    __tablename__ = 'simulation_runs'
    __table_args__ = (
        UniqueConstraint('workspace_id', 'version_id', 'id', name='uq_simulation_run_scope'),
        ForeignKeyConstraint(['workspace_id', 'version_id'], ['graph_materializations.workspace_id', 'graph_materializations.version_id']),
        CheckConstraint("status IN ('running', 'paused')"),
        CheckConstraint("boundary IN ('exclusive', 'inclusive')"),
        CheckConstraint('interval_seconds BETWEEN 1 AND 3600 AND tick >= 0 AND revision > 0'),
        CheckConstraint('seed BETWEEN -2147483648 AND 2147483647'),
        Index('ix_simulation_runs_scope', 'workspace_id', 'version_id', 'created_at'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(String(36))
    version_id: Mapped[str] = mapped_column(String(36))
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    seed: Mapped[int] = mapped_column(Integer, default=0)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=5)
    boundary: Mapped[str] = mapped_column(String(12), default='exclusive')
    status: Mapped[str] = mapped_column(String(12), default='running')
    tick: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    overrides: Mapped[dict] = mapped_column(DOCUMENT, default=dict)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_batch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SimulationSensor(Base):
    __tablename__ = 'simulation_sensors'
    __table_args__ = (
        ForeignKeyConstraint(['workspace_id', 'version_id', 'run_id'], ['simulation_runs.workspace_id', 'simulation_runs.version_id', 'simulation_runs.id']),
        UniqueConstraint('workspace_id', 'version_id', 'run_id', 'sensor_id', name='uq_simulation_sensor_scope'),
    )
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sensor_id: Mapped[str] = mapped_column(String(512), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(36))
    version_id: Mapped[str] = mapped_column(String(36))
    entity_id: Mapped[str] = mapped_column(String(36))
    properties: Mapped[dict] = mapped_column(DOCUMENT)
    sources: Mapped[list] = mapped_column(DOCUMENT)


class SimulationReading(Base):
    __tablename__ = 'simulation_readings'
    __table_args__ = (
        ForeignKeyConstraint(['workspace_id', 'version_id', 'run_id', 'sensor_id'], ['simulation_sensors.workspace_id', 'simulation_sensors.version_id', 'simulation_sensors.run_id', 'simulation_sensors.sensor_id']),
        CheckConstraint("quality IN ('good', 'missing', 'bad', 'config_missing', 'config_invalid')"),
        CheckConstraint("(quality = 'good' AND value IS NOT NULL) OR quality = 'bad' OR (quality IN ('missing', 'config_missing', 'config_invalid') AND value IS NULL)"),
        CheckConstraint('value IS NULL OR (value >= -1000000000000000000 AND value <= 1000000000000000000)'),
        CheckConstraint('is_simulated = true'),
        Index('ix_simulation_readings_scope_time', 'workspace_id', 'version_id', 'run_id', 'observed_at'),
        Index('ix_simulation_readings_sensor_time', 'workspace_id', 'version_id', 'run_id', 'sensor_id', 'observed_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, 'sqlite'), primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(36))
    version_id: Mapped[str] = mapped_column(String(36))
    run_id: Mapped[str] = mapped_column(String(36))
    sensor_id: Mapped[str] = mapped_column(String(512))
    value: Mapped[Decimal | None] = mapped_column(Numeric(30, 10), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    quality: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True)


@lru_cache
def get_engine():
    return create_engine(postgres_url(), pool_pre_ping=True, hide_parameters=True,
                         connect_args={'connect_timeout': 3})


def get_session():
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session
