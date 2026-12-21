from datetime import timedelta, timezone
from hashlib import sha256
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select, update

from backend.api import Body, DB, Scope, fail, resource
from backend.db import DraftEvent, GraphMaterialization, PublishedVersion, QueryTarget, Workspace, new_id, utcnow
from backend.graph_store import GraphError, get_graph_store
from backend.ontology import validate_ontology


router = APIRouter(prefix='/api/workspaces/{workspace_id}')
Store = Annotated[object, Depends(get_graph_store)]
LEASE = timedelta(minutes=5)


class InstantiateBody(Body):
    expected_digest: str | None = Field(default=None, max_length=64)


class TargetBody(Body):
    version_id: str
    expected_revision: int = Field(ge=0, strict=True)


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def state_json(state, version):
    retry_after = 0
    if state is not None and state.status == 'instantiating' and state.started_at:
        retry_after = max(0, int((_aware(state.started_at) + LEASE - utcnow()).total_seconds()))
    return {'version_id': version.id, 'status': state.status if state else 'published',
            'attempts': state.attempts if state else 0, 'queryable': bool(state and state.last_success_at),
            'counts': state.counts if state else {}, 'last_error': state.last_error if state else None,
            'retry_after_seconds': retry_after}


def state_for(db, version, lock=False):
    statement = select(GraphMaterialization).where(GraphMaterialization.version_id == version.id,
                                                  GraphMaterialization.workspace_id == version.workspace_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return db.scalar(statement)


def graph_audit(db, version, action, **details):
    db.add(DraftEvent(workspace_id=version.workspace_id, action=action,
                      details=dict(details, version_id=version.id)))


def finish_attempt(db, version_id, attempt_id, counts=None, error=None):
    owner = db.scalar(select(GraphMaterialization.workspace_id).where(GraphMaterialization.version_id == version_id))
    if owner is None:
        return False
    db.scalar(select(Workspace.id).where(Workspace.id == owner).with_for_update())
    values = {'status': 'failed' if error else 'succeeded', 'last_error': error, 'finished_at': utcnow()}
    if error is None:
        values.update(counts=counts, last_success_at=utcnow())
    result = db.execute(update(GraphMaterialization).where(GraphMaterialization.version_id == version_id,
                        GraphMaterialization.attempt_id == attempt_id, GraphMaterialization.status == 'instantiating').values(**values))
    return result.rowcount == 1


def valid_snapshot(version):
    snapshot = version.snapshot
    try:
        digest = sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        review = snapshot['review']
        if (digest != version.digest or not review['reviewer'] or review['revision'] <= 0
                or review['mapping_revision'] != snapshot['mapping']['revision']
                or any(item['id'] not in snapshot['resolutions'] for item in snapshot.get('conflicts', []))):
            fail(409, 'invalid_published_snapshot')
        validate_ontology(snapshot['ontology'])
    except (KeyError, TypeError, ValueError):
        fail(409, 'invalid_published_snapshot')


def graph_failure(error):
    if isinstance(error, GraphError) and error.code == 'query_too_broad':
        fail(422, error.code)
    fail(503, error.code if isinstance(error, GraphError) else 'graph_write_failed')


@router.get('/versions/{version_id}/materialization')
def materialization(version_id: str, scope: Scope, db: DB):
    version = resource(db, PublishedVersion, version_id, scope.id)
    return state_json(state_for(db, version), version)


@router.post('/versions/{version_id}/instantiate')
def instantiate(version_id: str, body: InstantiateBody, scope: Scope, db: DB, store: Store):
    version = resource(db, PublishedVersion, version_id, scope.id)
    if body.expected_digest is not None and body.expected_digest != version.digest:
        fail(409, 'snapshot_changed')
    valid_snapshot(version)
    db.scalar(select(Workspace.id).where(Workspace.id == scope.id).with_for_update())
    # Serialize initial claims even for a legacy version without a state row.
    db.scalar(select(PublishedVersion.id).where(PublishedVersion.id == version.id).with_for_update())
    state = state_for(db, version, lock=True)
    if state is None:
        state = GraphMaterialization(version_id=version.id, workspace_id=scope.id, snapshot_digest=version.digest,
                                      status='published', attempts=0, counts={})
        db.add(state)
        db.flush()
    if state.snapshot_digest != version.digest:
        fail(409, 'snapshot_changed')
    if state.status == 'instantiating' and state.started_at and _aware(state.started_at) + LEASE > utcnow():
        fail(409, 'materialization_in_progress', retry_after_seconds=state_json(state, version)['retry_after_seconds'])
    attempt_id = new_id()
    state.status, state.attempt_id, state.started_at = 'instantiating', attempt_id, utcnow()
    state.attempts += 1
    state.finished_at, state.last_error = None, None
    graph_audit(db, version, 'graph_attempt_started', attempt_id=attempt_id, attempt=state.attempts)
    db.commit()
    try:
        counts = store.write(scope.id, version.id, version.digest, version.snapshot['ontology'])
    except Exception as error:
        code = error.code if isinstance(error, GraphError) else 'graph_write_failed'
        finished = finish_attempt(db, version.id, attempt_id, error=code)
        if finished:
            graph_audit(db, version, 'graph_attempt_failed', attempt_id=attempt_id, error=code)
        db.commit()
        if not finished:
            fail(409, 'attempt_superseded')
        graph_failure(error)
    finished = finish_attempt(db, version.id, attempt_id, counts=counts)
    if finished:
        graph_audit(db, version, 'graph_attempt_succeeded', attempt_id=attempt_id, counts=counts)
    db.commit()
    if not finished:
        fail(409, 'attempt_superseded')
    return state_json(state_for(db, version), version)


@router.get('/query-target')
def query_target(scope: Scope, db: DB):
    value = db.get(QueryTarget, scope.id)
    return {'version_id': value.version_id if value else None, 'revision': value.revision if value else 0}


@router.put('/query-target')
def change_target(body: TargetBody, scope: Scope, db: DB, store: Store):
    db.scalar(select(Workspace.id).where(Workspace.id == scope.id).with_for_update())
    current = db.scalar(select(QueryTarget).where(QueryTarget.workspace_id == scope.id).with_for_update().execution_options(populate_existing=True))
    if body.expected_revision != (current.revision if current else 0):
        fail(409, 'revision_changed')
    version = resource(db, PublishedVersion, body.version_id, scope.id)
    state = state_for(db, version, lock=True)
    if state is None or state.status != 'succeeded' or state.last_success_at is None:
        fail(409, 'materialization_required')
    try:
        store.verify(scope.id, version.id, version.digest, state.counts)
    except GraphError as error:
        graph_failure(error)
    if current:
        current.version_id, current.revision, current.selected_at = version.id, current.revision + 1, utcnow()
    else:
        current = QueryTarget(workspace_id=scope.id, version_id=version.id, revision=1, selected_at=utcnow())
        db.add(current)
    graph_audit(db, version, 'query_target_changed', revision=current.revision)
    db.commit()
    return {'version_id': current.version_id, 'revision': current.revision}


def readable_version(db, workspace_id, version_id):
    if version_id is None:
        target = db.get(QueryTarget, workspace_id)
        if target is None:
            fail(409, 'query_target_required')
        version_id = target.version_id
    version = resource(db, PublishedVersion, version_id, workspace_id)
    state = state_for(db, version)
    # A failed repeat attempt does not invalidate a previously committed immutable graph.
    if state is None or state.last_success_at is None:
        fail(409, 'materialization_required')
    return version


class DeviceQuery(Body):
    system: str | None = Field(default=None, min_length=1, max_length=200)
    module: str | None = Field(default=None, min_length=1, max_length=200)
    device: str | None = Field(default=None, min_length=1, max_length=200)
    device_id: str | None = Field(default=None, min_length=1, max_length=128)
    module_is_null: bool | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class SourceQuery(Body):
    sensor_id: str | None = Field(default=None, min_length=1, max_length=512)
    device_id: str | None = Field(default=None, min_length=1, max_length=128)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


def device_results(scope, db, store, version_id, query):
    if query.module is not None and query.module_is_null is True:
        fail(422, 'conflicting_module_filters')
    version = readable_version(db, scope.id, version_id)
    filters = query.model_dump(exclude={'offset', 'limit'})
    try:
        value = store.devices(scope.id, version.id, version.digest, filters, query.offset, query.limit)
    except GraphError as error:
        graph_failure(error)
    return dict(value, version_id=version.id)


def source_results(scope, db, store, version_id, query):
    if query.sensor_id is None and query.device_id is None:
        fail(422, 'source_filter_required')
    version = readable_version(db, scope.id, version_id)
    try:
        associations = store.sources(scope.id, version.id, version.digest, query.sensor_id, query.device_id)
    except GraphError as error:
        graph_failure(error)
    keys = {(source['sheet'], source['row']) for association in associations for source in association['sources']}
    rows = [record for record in version.snapshot['source_records']
            if (record['source']['sheet'], record['source']['row']) in keys]
    return {'version_id': version.id, 'total': len(rows), 'records': rows[query.offset:query.offset + query.limit], 'associations': associations}


@router.get('/graph/devices')
def current_devices(scope: Scope, db: DB, store: Store, query: Annotated[DeviceQuery, Query()]):
    return device_results(scope, db, store, None, query)


@router.get('/versions/{version_id}/graph/devices')
def version_devices(version_id: str, scope: Scope, db: DB, store: Store, query: Annotated[DeviceQuery, Query()]):
    return device_results(scope, db, store, version_id, query)


@router.get('/graph/sources')
def current_sources(scope: Scope, db: DB, store: Store, query: Annotated[SourceQuery, Query()]):
    return source_results(scope, db, store, None, query)


@router.get('/versions/{version_id}/graph/sources')
def version_sources(version_id: str, scope: Scope, db: DB, store: Store, query: Annotated[SourceQuery, Query()]):
    return source_results(scope, db, store, version_id, query)


@router.get('/versions/{version_id}/materialization/events')
def materialization_events(version_id: str, scope: Scope, db: DB):
    resource(db, PublishedVersion, version_id, scope.id)
    rows = db.scalars(select(DraftEvent).where(DraftEvent.workspace_id == scope.id,
                      DraftEvent.details['version_id'].as_string() == version_id)
                      .order_by(DraftEvent.created_at, DraftEvent.id))
    return {'events': [{'action': row.action, 'details': row.details, 'created_at': row.created_at.isoformat()} for row in rows]}
