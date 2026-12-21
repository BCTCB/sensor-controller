from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
from typing import Annotated, Literal
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import ROOT
from backend.db import Draft, DraftEvent, GraphMaterialization, ImportBatch, PublishedVersion, Workspace, get_session, new_id, utcnow
from backend.etl import HEADER_ALIASES, parse_workbook
from backend.ontology import build_payload, materialize


router = APIRouter(prefix='/api')
DB = Annotated[Session, Depends(get_session)]


def fail(status, code, **details):
    raise HTTPException(status, detail={'code': code, **details})


def workspace_access(workspace_id: str, db: DB, authorization: Annotated[str | None, Header()] = None):
    if not authorization or not authorization.startswith('Bearer '):
        fail(401, 'workspace_access_required')
    digest = sha256(authorization[7:].encode()).hexdigest()
    workspace = db.scalar(select(Workspace).where(Workspace.token_digest == digest))
    if workspace is None:
        fail(401, 'invalid_workspace_access')
    if workspace.id != workspace_id:
        fail(403, 'workspace_mismatch')
    return workspace


Scope = Annotated[Workspace, Depends(workspace_access)]


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class WorkspaceBody(Body):
    name: str = Field(min_length=1, max_length=120)


class Revision(Body):
    expected_revision: int = Field(gt=0, strict=True)


class MappingBody(Revision):
    sheet_mappings: dict[str, dict]


class Choice(Body):
    conflict_id: str
    strategy: Literal['select', 'retain_all'] = 'select'
    variant_index: int | None = Field(default=None, ge=0, strict=True)
    reason: str = Field(min_length=1, max_length=1000)


class ResolutionBody(Revision):
    resolutions: list[Choice] = Field(min_length=1, max_length=2000)


class ReviewBody(Revision):
    decision: Literal['approve', 'return']
    reviewer: str = Field(min_length=1, max_length=100)
    note: str = Field(default='', max_length=2000)


def resource(db, model, identifier, workspace_id, lock=False):
    statement = select(model).where(model.id == identifier, model.workspace_id == workspace_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    value = db.scalar(statement)
    if value is None:
        fail(404, 'resource_not_found')
    return value


def check_revision(value, expected):
    if value.revision != expected:
        fail(409, 'revision_changed', current_revision=value.revision)


def audit(db, workspace_id, action, batch=None, draft=None, **details):
    db.add(DraftEvent(workspace_id=workspace_id, import_id=batch.id if batch else None,
                      draft_id=draft.id if draft else None, action=action, details=details))


def batch_json(batch):
    return {'id': batch.id, 'filename': batch.filename, 'revision': batch.revision,
            'source_digest': batch.source_digest, 'summary': batch.parsed['summary'],
            'mappings': batch.mappings,
            'sheets': [{key: value for key, value in sheet.items() if key != 'unparsed_rows'}
                       for sheet in batch.parsed['sheets']]}


def checked_source(batch):
    path = Path(os.getenv('UPLOAD_DIR', str(ROOT / '.local/uploads'))) / batch.storage_key
    try:
        digest = sha256(path.read_bytes()).hexdigest()
    except OSError:
        fail(409, 'source_file_unavailable')
    if digest != batch.source_digest:
        fail(409, 'source_integrity_changed')
    return path


def blockers(draft, batch):
    values = []
    if draft.mapping_revision != batch.revision or draft.status == 'stale':
        values.append({'code': 'mapping_changed'})
    errors = [issue for issue in draft.payload['issues'] if issue['severity'] == 'error']
    if errors:
        values.append({'code': 'parse_errors', 'count': len(errors)})
    values.extend({'code': 'unresolved_conflict', 'conflict_id': conflict['id']}
                  for conflict in draft.payload['conflicts'] if conflict['id'] not in draft.resolutions)
    return values


def draft_json(draft, batch):
    return {'id': draft.id, 'import_id': draft.import_id, 'revision': draft.revision,
            'mapping_revision': draft.mapping_revision, 'current_mapping_revision': batch.revision,
            'status': draft.status, 'stale': draft.mapping_revision != batch.revision or draft.status == 'stale',
            'approval': draft.approval, 'ontology': materialize(draft.payload, draft.resolutions),
            'conflicts': draft.payload['conflicts'], 'resolutions': draft.resolutions,
            'summary': draft.payload['source_summary'], 'issues': draft.payload['issues'],
            'blockers': blockers(draft, batch)}


def locked_draft(db, identifier, workspace_id, expected):
    draft = resource(db, Draft, identifier, workspace_id)
    batch = resource(db, ImportBatch, draft.import_id, workspace_id, lock=True)
    draft = resource(db, Draft, identifier, workspace_id, lock=True)
    check_revision(draft, expected)
    return draft, batch


def version_json(version, include_snapshot=True):
    value = {'id': version.id, 'number': version.number, 'draft_id': version.draft_id,
             'digest': version.digest, 'created_at': version.created_at.isoformat()}
    if include_snapshot:
        value['snapshot'] = {key: item for key, item in version.snapshot.items() if key != 'source_records'}
    return value


@router.post('/workspaces', status_code=201)
def create_workspace(body: WorkspaceBody, db: DB):
    token = secrets.token_urlsafe(32)
    value = Workspace(name=body.name, token_digest=sha256(token.encode()).hexdigest())
    db.add(value)
    db.commit()
    return {'id': value.id, 'name': value.name, 'access_token': token}


@router.get('/workspaces/{workspace_id}')
def get_workspace(scope: Scope):
    return {'id': scope.id, 'name': scope.name, 'fields': sorted(set(HEADER_ALIASES.values()))}


@router.get('/workspaces/{workspace_id}/imports')
def list_imports(scope: Scope, db: DB):
    rows = db.scalars(select(ImportBatch).where(ImportBatch.workspace_id == scope.id).order_by(ImportBatch.created_at.desc()))
    return {'imports': [batch_json(row) for row in rows]}


@router.post('/workspaces/{workspace_id}/imports', status_code=201)
def upload(scope: Scope, db: DB, file: UploadFile = File(...)):
    filename = (file.filename or '').replace('\\', '/').rsplit('/', 1)[-1]
    content = file.file.read(20 * 1024 * 1024 + 1)
    if not filename.lower().endswith('.xlsx') or not content or len(content) > 20 * 1024 * 1024:
        fail(422, 'invalid_workbook')
    try:
        with ZipFile(BytesIO(content)) as archive:
            if len(archive.infolist()) > 5000 or sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                fail(422, 'workbook_too_large')
    except BadZipFile:
        fail(422, 'invalid_workbook')
    identifier = new_id()
    key = scope.id + '/' + identifier + '.xlsx'
    path = Path(os.getenv('UPLOAD_DIR', str(ROOT / '.local/uploads'))) / key
    succeeded = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open('xb') as handle:
            handle.write(content)
        path.chmod(0o600)
        parsed = parse_workbook(path)
        parsed['source']['path'] = filename[:200]
        batch = ImportBatch(id=identifier, workspace_id=scope.id, filename=filename[:200], storage_key=key,
                            source_digest=parsed['source']['sha256'], parsed=parsed, mappings={}, revision=1)
        db.add(batch)
        db.flush()
        audit(db, scope.id, 'uploaded', batch=batch, source_digest=batch.source_digest)
        db.commit()
        succeeded = True
        return batch_json(batch)
    except (ValueError, KeyError, BadZipFile, InvalidFileException):
        fail(422, 'invalid_workbook')
    except OSError:
        fail(503, 'upload_storage_unavailable')
    finally:
        if not succeeded:
            db.rollback()
            path.unlink(missing_ok=True)


@router.get('/workspaces/{workspace_id}/imports/{batch_id}')
def get_import(batch_id: str, scope: Scope, db: DB):
    return batch_json(resource(db, ImportBatch, batch_id, scope.id))


@router.get('/workspaces/{workspace_id}/imports/{batch_id}/events')
def import_events(batch_id: str, scope: Scope, db: DB):
    resource(db, ImportBatch, batch_id, scope.id)
    rows = db.scalars(select(DraftEvent).where(DraftEvent.workspace_id == scope.id, DraftEvent.import_id == batch_id)
                      .order_by(DraftEvent.created_at, DraftEvent.id))
    return {'events': [{'id': row.id, 'action': row.action, 'details': row.details, 'created_at': row.created_at.isoformat()} for row in rows]}


def page_records(records, sheet, row, offset, limit):
    selected = [record for record in records if (sheet is None or record['source']['sheet'] == sheet)
                and (row is None or record['source']['row'] == row)]
    return {'total': len(selected), 'records': selected[offset:offset + limit]}


@router.get('/workspaces/{workspace_id}/imports/{batch_id}/preview')
def preview(batch_id: str, scope: Scope, db: DB, sheet: str | None = None,
            offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    batch = resource(db, ImportBatch, batch_id, scope.id)
    records = list(batch.parsed['records'])
    for info in batch.parsed['sheets']:
        records.extend({'source': {'sheet': info['name'], 'row': entry['row']},
                        'cells': entry['cells'], 'normalized': {}} for entry in info.get('unparsed_rows', []))
    return dict(page_records(records, sheet, None, offset, limit), summary=batch.parsed['summary'])


@router.put('/workspaces/{workspace_id}/imports/{batch_id}/mapping')
def change_mapping(batch_id: str, body: MappingBody, scope: Scope, db: DB):
    batch = resource(db, ImportBatch, batch_id, scope.id, lock=True)
    check_revision(batch, body.expected_revision)
    mappings = dict(batch.mappings, **body.sheet_mappings)
    path = checked_source(batch)
    try:
        parsed = parse_workbook(path, mappings)
    except (ValueError, TypeError, KeyError):
        fail(422, 'invalid_mapping')
    except OSError:
        fail(409, 'source_file_unavailable')
    if parsed['source']['sha256'] != batch.source_digest:
        fail(409, 'source_integrity_changed')
    parsed['source']['path'] = batch.filename
    previous = deepcopy(batch.mappings)
    batch.mappings, batch.parsed = mappings, parsed
    batch.revision += 1
    audit(db, scope.id, 'mapping_changed', batch=batch, before=previous, after=mappings, revision=batch.revision)
    for value in db.scalars(select(Draft).where(Draft.workspace_id == scope.id, Draft.import_id == batch.id).with_for_update()):
        value.revision += 1
        value.status, value.approval = 'stale', None
        audit(db, scope.id, 'mapping_invalidated', batch=batch, draft=value, mapping_revision=batch.revision)
    db.commit()
    return batch_json(batch)


@router.post('/workspaces/{workspace_id}/imports/{batch_id}/drafts', status_code=201)
def generate_draft(batch_id: str, body: Revision, scope: Scope, db: DB):
    batch = resource(db, ImportBatch, batch_id, scope.id, lock=True)
    check_revision(batch, body.expected_revision)
    checked_source(batch)
    value = Draft(workspace_id=scope.id, import_id=batch.id, mapping_revision=batch.revision,
                  revision=1, payload=build_payload(batch.parsed), resolutions={}, status='draft')
    db.add(value)
    db.flush()
    audit(db, scope.id, 'generated', batch=batch, draft=value, mapping_revision=batch.revision)
    db.commit()
    return draft_json(value, batch)


@router.get('/workspaces/{workspace_id}/drafts')
def list_drafts(scope: Scope, db: DB):
    rows = db.scalars(select(Draft).where(Draft.workspace_id == scope.id).order_by(Draft.created_at.desc()))
    return {'drafts': [{'id': row.id, 'import_id': row.import_id, 'status': row.status, 'revision': row.revision} for row in rows]}


@router.get('/workspaces/{workspace_id}/drafts/{draft_id}')
def get_draft(draft_id: str, scope: Scope, db: DB):
    value = resource(db, Draft, draft_id, scope.id)
    return draft_json(value, resource(db, ImportBatch, value.import_id, scope.id))


@router.post('/workspaces/{workspace_id}/drafts/{draft_id}/recompute')
def recompute(draft_id: str, body: Revision, scope: Scope, db: DB):
    value, batch = locked_draft(db, draft_id, scope.id, body.expected_revision)
    checked_source(batch)
    value.payload, value.resolutions, value.approval = build_payload(batch.parsed), {}, None
    value.mapping_revision, value.status = batch.revision, 'draft'
    value.revision += 1
    audit(db, scope.id, 'recomputed', batch=batch, draft=value, mapping_revision=batch.revision, revision=value.revision)
    db.commit()
    return draft_json(value, batch)


@router.put('/workspaces/{workspace_id}/drafts/{draft_id}/resolutions')
def resolve(draft_id: str, body: ResolutionBody, scope: Scope, db: DB):
    value, batch = locked_draft(db, draft_id, scope.id, body.expected_revision)
    if value.mapping_revision != batch.revision:
        fail(409, 'mapping_changed')
    conflicts = {entry['id']: entry for entry in value.payload['conflicts']}
    choices = deepcopy(value.resolutions)
    for entry in body.resolutions:
        if entry.conflict_id not in conflicts:
            fail(422, 'invalid_resolution')
        conflict = conflicts[entry.conflict_id]
        if entry.strategy == 'retain_all':
            if (entry.variant_index is not None or conflict['field'] not in {'instrument', 'instrument_function', 'device_function'}
                    or not all(isinstance(item['value'], str) for item in conflict['variants'])):
                fail(422, 'invalid_resolution')
        elif entry.variant_index is None or entry.variant_index >= len(conflict['variants']):
            fail(422, 'invalid_resolution')
        choices[entry.conflict_id] = {'strategy': entry.strategy, 'variant_index': entry.variant_index, 'reason': entry.reason}
    value.resolutions, value.approval, value.status = choices, None, 'draft'
    value.revision += 1
    audit(db, scope.id, 'resolutions_changed', batch=batch, draft=value,
          choices=[entry.model_dump() for entry in body.resolutions], revision=value.revision)
    db.commit()
    return draft_json(value, batch)


@router.post('/workspaces/{workspace_id}/drafts/{draft_id}/review')
def review(draft_id: str, body: ReviewBody, scope: Scope, db: DB):
    value, batch = locked_draft(db, draft_id, scope.id, body.expected_revision)
    if value.mapping_revision != batch.revision:
        fail(409, 'mapping_changed')
    if body.decision == 'approve' and blockers(value, batch):
        fail(409, 'blocking_issues', blockers=blockers(value, batch))
    if body.decision == 'return' and not body.note:
        fail(422, 'return_note_required')
    value.revision += 1
    value.status = 'approved' if body.decision == 'approve' else 'returned'
    value.approval = {'revision': value.revision, 'mapping_revision': batch.revision,
                      'reviewer': body.reviewer, 'note': body.note, 'approved_at': utcnow().isoformat()} if body.decision == 'approve' else None
    audit(db, scope.id, 'approved' if body.decision == 'approve' else 'returned', batch=batch, draft=value,
          reviewer=body.reviewer, note=body.note, revision=value.revision)
    db.commit()
    return draft_json(value, batch)


@router.post('/workspaces/{workspace_id}/drafts/{draft_id}/publish', status_code=201)
def publish(draft_id: str, body: Revision, scope: Scope, db: DB):
    workspace = db.scalar(select(Workspace).where(Workspace.id == scope.id).with_for_update().execution_options(populate_existing=True))
    value, batch = locked_draft(db, draft_id, scope.id, body.expected_revision)
    problems = blockers(value, batch)
    if problems:
        fail(409, 'blocking_issues', blockers=problems)
    if (value.status != 'approved' or not value.approval or value.approval['revision'] != value.revision
            or value.approval['mapping_revision'] != batch.revision):
        fail(409, 'review_required')
    checked_source(batch)
    snapshot = {'ontology': materialize(value.payload, value.resolutions), 'review': deepcopy(value.approval),
                'conflicts': deepcopy(value.payload['conflicts']),
                'resolutions': deepcopy(value.resolutions), 'source': deepcopy(value.payload['source']),
                'source_summary': deepcopy(value.payload['source_summary']),
                'mapping': {'revision': batch.revision, 'sheet_mappings': deepcopy(batch.mappings)},
                'source_records': deepcopy(value.payload['source_records'])}
    digest = sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    version = PublishedVersion(workspace_id=scope.id, draft_id=value.id, number=workspace.next_version,
                               digest=digest, snapshot=snapshot)
    workspace.next_version += 1
    db.add(version)
    db.flush()
    db.add(GraphMaterialization(version_id=version.id, workspace_id=scope.id, snapshot_digest=digest,
                                status='published', attempts=0, counts={}))
    audit(db, scope.id, 'published', batch=batch, draft=value, version_id=version.id, number=version.number, digest=digest)
    db.commit()
    return version_json(version)


@router.get('/workspaces/{workspace_id}/versions')
def list_versions(scope: Scope, db: DB):
    rows = db.scalars(select(PublishedVersion).where(PublishedVersion.workspace_id == scope.id).order_by(PublishedVersion.number.desc()))
    return {'versions': [version_json(row, False) for row in rows]}


@router.get('/workspaces/{workspace_id}/versions/{version_id}')
def get_version(version_id: str, scope: Scope, db: DB):
    return version_json(resource(db, PublishedVersion, version_id, scope.id))


@router.get('/workspaces/{workspace_id}/versions/{version_id}/sources')
def version_sources(version_id: str, scope: Scope, db: DB, sheet: str | None = None,
                    row: int | None = Query(None, ge=1), offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    value = resource(db, PublishedVersion, version_id, scope.id)
    return dict(page_records(value.snapshot['source_records'], sheet, row, offset, limit), source=value.snapshot['source'])


@router.get('/workspaces/{workspace_id}/drafts/{draft_id}/events')
def events(draft_id: str, scope: Scope, db: DB):
    resource(db, Draft, draft_id, scope.id)
    rows = db.scalars(select(DraftEvent).where(DraftEvent.workspace_id == scope.id, DraftEvent.draft_id == draft_id)
                      .order_by(DraftEvent.created_at, DraftEvent.id))
    return {'events': [{'id': row.id, 'action': row.action, 'details': row.details, 'created_at': row.created_at.isoformat()} for row in rows]}
