import { useEffect, useState, type FormEvent } from 'react'
import { GraphPanel } from './graph'
import { QueryPanel } from './query'

type Workspace = { id: string, name: string, access_token: string }
type Summary = Record<string, number>
type Sheet = { name: string, header_row: number | null, columns: { column: number, header: unknown, field: string | null }[] }
type Batch = { id: string, filename: string, revision: number, summary: Summary, sheets: Sheet[] }
type SourceRow = { source: { sheet: string, row: number }, normalized: Record<string, unknown>, cells: Record<string, { value: unknown }> }
type Variant = { value: unknown, sources: { sheet: string, row: number, cells: string[] }[] }
type Conflict = { id: string, entity_name: string, field: string, variants: Variant[] }
type Ontology = { types: { name: string }[], instances: { id: string, type: string, name: string, properties: Record<string, unknown> }[], relations: unknown[] }
type Draft = { id: string, import_id: string, revision: number, status: string, stale: boolean, approval: { reviewer: string } | null,
  ontology: Ontology, conflicts: Conflict[], resolutions: Record<string, { strategy?: string, variant_index: number | null, reason: string }>, summary: Summary,
  blockers: { code: string }[] }
type DraftItem = Pick<Draft, 'id' | 'import_id' | 'status' | 'revision'>
type Version = { id: string, number: number, digest: string, snapshot?: { ontology: Ontology, review: { reviewer: string }, source_summary: Summary } }
type Change = { id: string, action: string, created_at: string }

const labels: Record<string, string> = {
  station: '场站', unit: '机组位号', system: '辅助系统', module: '子模块', device: '设备名称', device_function: '设备功能',
  process_flow: '工艺走向', instrument: '仪表名称', instrument_id: '仪表 ID', instrument_function: '仪表功能',
  unit_name: '单位', range_min: '量程最小值', range_max: '量程最大值', alarm_l: 'L', alarm_h: 'H', alarm_ll: 'LL', alarm_hh: 'HH',
  signal_type: '信号类型', switch_logic: '开关量逻辑', fault_logic: '原始逻辑说明', remark: '备注',
  Station: '场站', Unit: '机组', System: '系统', Module: '模块', Device: '设备', Sensor: '测点',
}
const messages: Record<string, string> = {
  workspace_access_required: '请选择可访问的工作空间。', invalid_workspace_access: '工作空间访问凭据失效。',
  workspace_mismatch: '无法访问其他工作空间。', resource_not_found: '当前工作空间中没有这条记录。',
  invalid_workbook: '请上传有效且非空的 XLSX 文件，最大 20 MB。', workbook_too_large: '工作簿解压后的内容过大。',
  invalid_mapping: '字段映射无效，请检查表头行和字段选择。', revision_changed: '内容已更新，请重新载入后操作。',
  mapping_changed: '映射已更新，请先重算草稿。', blocking_issues: '请先解决阻断问题并重新审核。',
  review_required: '请先确认审核当前草稿。', invalid_resolution: '候选值无效，请重新载入草稿。',
  return_note_required: '退回时请填写审核意见。', database_unavailable: '数据服务暂不可用，请检查服务及数据库迁移状态。',
  source_file_unavailable: '原始上传文件不可用，请检查上传文件存储。', upload_storage_unavailable: '上传文件存储暂不可用。',
  source_integrity_changed: '原始上传文件已改变，请重新上传为新的导入批次。',
}
const actions: Record<string, string> = { generated: '生成草稿', mapping_invalidated: '映射更新，审核失效',
  recomputed: '重新计算', resolutions_changed: '处理属性冲突', approved: '确认审核', returned: '退回', published: '发布版本' }

function savedWorkspaces(): Workspace[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem('sensor.workspaces.v1') || '[]')
    return Array.isArray(value) ? value.filter(item => typeof item?.id === 'string' && typeof item?.access_token === 'string' && typeof item?.name === 'string') : []
  } catch { return [] }
}

async function request<T>(path: string, workspace: Workspace | null, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (workspace) headers.set('Authorization', 'Bearer ' + workspace.access_token)
  if (typeof options.body === 'string') headers.set('Content-Type', 'application/json')
  const response = await fetch(path, { ...options, headers })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw Error(messages[body.detail?.code] || '提交内容不完整或服务暂不可用，请检查后重试。')
  }
  return response.json()
}

function Count({ value }: { value: Summary }) {
  return <p className="counts">完整路径 {value.path_count} · 有测点路径 {value.associated_path_count} ·
    无测点路径 {value.unlinked_path_count} · 测点 ID {value.id_count} · 关联 {value.pair_count}</p>
}

export function Workflow() {
  const [spaces, setSpaces] = useState<Workspace[]>(savedWorkspaces)
  const [selected, setSelected] = useState(() => localStorage.getItem('sensor.currentWorkspace.v1') || '')
  const workspace = spaces.find(item => item.id === selected) || null
  const prefix = '/api/workspaces/' + selected
  const [name, setName] = useState('')
  const [working, setWorking] = useState(false)
  const [loadingWorkspace, setLoadingWorkspace] = useState(false)
  const [graphBusy, setGraphBusy] = useState(false)
  const busy = working || loadingWorkspace || graphBusy
  const [error, setError] = useState('')
  const [imports, setImports] = useState<Batch[]>([])
  const [drafts, setDrafts] = useState<DraftItem[]>([])
  const [versions, setVersions] = useState<Version[]>([])
  const [fields, setFields] = useState<string[]>([])
  const [file, setFile] = useState<File | null>(null)
  const [batch, setBatch] = useState<Batch | null>(null)
  const [sheetName, setSheetName] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [preview, setPreview] = useState<{ total: number, records: SourceRow[] }>({ total: 0, records: [] })
  const [draft, setDraft] = useState<Draft | null>(null)
  const [choices, setChoices] = useState<Record<string, { index: string, reason: string }>>({})
  const [reviewer, setReviewer] = useState('')
  const [note, setNote] = useState('')
  const [history, setHistory] = useState<Change[]>([])
  const [version, setVersion] = useState<Version | null>(null)
  const [versionSources, setVersionSources] = useState<SourceRow[]>([])

  function chooseBatch(value: Batch) { setBatch(value); setSheetName(value.sheets[0]?.name || '') }
  function chooseDraft(value: Draft) {
    setDraft(value)
    setChoices(Object.fromEntries(value.conflicts.map(conflict => {
      const choice = value.resolutions[conflict.id]
      return [conflict.id, { index: choice?.strategy === 'retain_all' ? 'all' : choice ? String(choice.variant_index) : '', reason: choice?.reason || '' }]
    })))
  }
  async function lists() {
    const [a, b, c] = await Promise.all([
      request<{ imports: Batch[] }>(prefix + '/imports', workspace),
      request<{ drafts: DraftItem[] }>(prefix + '/drafts', workspace),
      request<{ versions: Version[] }>(prefix + '/versions', workspace),
    ])
    setImports(a.imports); setDrafts(b.drafts); setVersions(c.versions)
  }
  async function perform(work: () => Promise<void>) {
    setWorking(true); setError('')
    try { await work() } catch (failure) { setError(failure instanceof Error ? failure.message : '操作失败，请重试。') }
    finally { setWorking(false) }
  }
  useEffect(() => {
    localStorage.setItem('sensor.workspaces.v1', JSON.stringify(spaces))
  }, [spaces])
  useEffect(() => {
    localStorage.setItem('sensor.currentWorkspace.v1', selected)
    setBatch(null); setDraft(null); setVersion(null); setVersionSources([]); setHistory([]); setPreview({ total: 0, records: [] })
    setImports([]); setDrafts([]); setVersions([]); setFile(null); setError(''); setReviewer(''); setNote('')
    setLoadingWorkspace(false)
    if (!workspace) return
    const controller = new AbortController()
    setLoadingWorkspace(true)
    Promise.all([
      request<{ fields: string[] }>(prefix, workspace, { signal: controller.signal }),
      request<{ imports: Batch[] }>(prefix + '/imports', workspace, { signal: controller.signal }),
      request<{ drafts: DraftItem[] }>(prefix + '/drafts', workspace, { signal: controller.signal }),
      request<{ versions: Version[] }>(prefix + '/versions', workspace, { signal: controller.signal }),
    ]).then(([info, a, b, c]) => { setFields(info.fields); setImports(a.imports); setDrafts(b.drafts); setVersions(c.versions) })
      .catch(failure => { if (!controller.signal.aborted) setError(String(failure.message)) })
      .finally(() => { if (!controller.signal.aborted) setLoadingWorkspace(false) })
    return () => controller.abort()
  }, [selected, workspace?.access_token])
  useEffect(() => {
    const sheet = batch?.sheets.find(item => item.name === sheetName)
    setHeaderRow(sheet?.header_row || 1)
    setMapping(Object.fromEntries((sheet?.columns || []).map(column => [String(column.column), column.field || ''])))
    setPreview({ total: 0, records: [] })
    if (!batch || !workspace || !sheet) return
    const controller = new AbortController()
    request<{ total: number, records: SourceRow[] }>(prefix + '/imports/' + batch.id + '/preview?sheet=' + encodeURIComponent(sheetName), workspace,
      { signal: controller.signal }).then(setPreview).catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [batch?.id, batch?.revision, sheetName, selected])
  useEffect(() => {
    setHistory([])
    if (!draft || !workspace) return
    const controller = new AbortController()
    request<{ events: Change[] }>(prefix + '/drafts/' + draft.id + '/events', workspace, { signal: controller.signal })
      .then(value => setHistory(value.events)).catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [draft?.id, draft?.revision, versions.length, selected])

  function submit(event: FormEvent, work: () => Promise<void>) { event.preventDefault(); void perform(work) }
  async function draftAction(action: string, extra: Record<string, unknown> = {}) {
    if (!draft) return
    const value = await request<Draft>(prefix + '/drafts/' + draft.id + '/' + action, workspace,
      { method: 'POST', body: JSON.stringify({ expected_revision: draft.revision, ...extra }) })
    chooseDraft(value); await lists()
  }

  return <section className="workflow" aria-label="导入与审核">
    <h1>本体导入与审核</h1>
    <p>上传工作簿，检查映射与来源，处理冲突后审核发布。所有原始行和两种路径统计都会保留。</p>
    {error && <div role="alert" className="error">{error}</div>}
    <section>
      <h2>工作空间</h2>
      <form onSubmit={event => submit(event, async () => {
        const value = await request<Workspace>('/api/workspaces', null, { method: 'POST', body: JSON.stringify({ name }) })
        setSpaces(previous => [...previous, value]); setSelected(value.id); setName('')
      })}>
        <label>工作空间名称<input value={name} onChange={event => setName(event.target.value)} required maxLength={120} /></label>
        <button disabled={busy}>创建工作空间</button>
        <label>当前工作空间<select value={selected} disabled={busy} onChange={event => setSelected(event.target.value)}>
          <option value="">请选择工作空间</option>{spaces.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>
      </form>
    </section>
    {workspace && <>
      <section>
        <h2>上传与预览</h2>
        <form onSubmit={event => submit(event, async () => {
          if (!file) return
          const form = new FormData(); form.append('file', file)
          chooseBatch(await request<Batch>(prefix + '/imports', workspace, { method: 'POST', body: form }))
          setDraft(null); await lists()
        })}>
          <label>选择工作簿<input key={selected} type="file" accept=".xlsx" required onChange={event => setFile(event.target.files?.[0] || null)} /></label>
          <button disabled={busy || !file}>上传并解析</button>
          <label>已有导入<select value={batch?.id || ''} disabled={busy} onChange={event => {
            const value = imports.find(item => item.id === event.target.value); if (value) { chooseBatch(value); setDraft(null) }
          }}><option value="">请选择导入</option>{imports.map(item => <option value={item.id} key={item.id}>{item.filename}</option>)}</select></label>
        </form>
        {batch && <>
          <Count value={batch.summary} />
          <p>结构问题 {batch.summary.error_count}，属性差异 {batch.summary.conflict_count}；有问题时可生成草稿检查，审核将阻止未解决的问题。</p>
          <label>工作表<select value={sheetName} disabled={busy} onChange={event => setSheetName(event.target.value)}>
            {batch.sheets.map(sheet => <option key={sheet.name}>{sheet.name}</option>)}</select></label>
          <details><summary>查看并修改字段映射</summary>
            <label>表头所在行<input type="number" min={1} value={headerRow} onChange={event => setHeaderRow(Number(event.target.value))} /></label>
            <div className="mapping-grid">{batch.sheets.find(sheet => sheet.name === sheetName)?.columns.map(column =>
              <label key={column.column}>{column.column}. {String(column.header ?? '未命名列')}
                <select aria-label={'映射列 ' + column.column} value={mapping[column.column] || ''}
                  onChange={event => setMapping(previous => ({ ...previous, [column.column]: event.target.value }))}>
                  <option value="">不映射</option>{fields.map(field => <option key={field} value={field}>{labels[field] || field}</option>)}
                </select></label>)}</div>
            <button disabled={busy} onClick={() => void perform(async () => {
              const value = await request<Batch>(prefix + '/imports/' + batch.id + '/mapping', workspace, { method: 'PUT', body: JSON.stringify({
                expected_revision: batch.revision, sheet_mappings: { [sheetName]: { header_row: headerRow,
                  columns: Object.fromEntries(Object.entries(mapping).map(([column, field]) => [column, field || null])) } },
              }) })
              setBatch(value)
              if (draft) chooseDraft(await request<Draft>(prefix + '/drafts/' + draft.id, workspace))
              await lists()
            })}>保存映射并重新解析</button>
          </details>
          <p>当前表共 {preview.total} 行，下方预览前 20 行。</p>
          <div className="table-scroll"><table><thead><tr><th>来源行</th><th>设备</th><th>模块</th><th>测点 ID</th><th>原始单元格</th></tr></thead>
            <tbody>{preview.records.map(row => <tr key={row.source.row}><td>{row.source.row}</td><td>{String(row.normalized.device ?? '')}</td>
              <td>{String(row.normalized.module ?? '（空模块）')}</td><td>{JSON.stringify(row.normalized.instrument_ids ?? [])}</td>
              <td><details><summary>查看原值</summary><pre>{JSON.stringify(row.cells, null, 2)}</pre></details></td></tr>)}</tbody></table></div>
          <button disabled={busy} onClick={() => void perform(async () => {
            chooseDraft(await request<Draft>(prefix + '/imports/' + batch.id + '/drafts', workspace,
              { method: 'POST', body: JSON.stringify({ expected_revision: batch.revision }) })); await lists()
          })}>生成本体草稿</button>
        </>}
      </section>
      <section>
        <h2>草稿审核</h2>
        <label>已有草稿<select value={draft?.id || ''} disabled={busy} onChange={event => { if (event.target.value) void perform(async () => {
          const value = await request<Draft>(prefix + '/drafts/' + event.target.value, workspace)
          chooseDraft(value); chooseBatch(await request<Batch>(prefix + '/imports/' + value.import_id, workspace))
        }) }}><option value="">请选择草稿</option>{drafts.map((item, index) => <option key={item.id} value={item.id}>草稿 {drafts.length - index} · {item.status}</option>)}</select></label>
        {draft && <>
          <p role="status">草稿状态：{({ draft: '待审核', returned: '已退回', approved: '已确认', stale: '映射已更新，请重算' })[draft.status] || draft.status}；修订 {draft.revision}；阻断问题 {draft.blockers.length}</p>
          <Count value={draft.summary} />
          <div className="type-counts">{draft.ontology.types.map(type => <span key={type.name}>{type.name}（{labels[type.name]}）：
            {draft.ontology.instances.filter(node => node.type === type.name).length}</span>)}</div>
          <p>以上是 6 类类型定义及各类实例数，共 {draft.ontology.relations.length} 条关系。空模块允许系统直接包含设备。</p>
          <button disabled={busy} onClick={() => void perform(() => draftAction('recompute'))}>按当前映射重算草稿</button>
          <h3>属性冲突</h3>
          {draft.conflicts.length === 0 && <p>没有属性冲突。</p>}
          {draft.conflicts.map(conflict => {
            const choice = choices[conflict.id] || { index: '', reason: '' }
            return <form className="conflict" key={conflict.id} onSubmit={event => submit(event, async () => {
              chooseDraft(await request<Draft>(prefix + '/drafts/' + draft.id + '/resolutions', workspace, { method: 'PUT', body: JSON.stringify({
                expected_revision: draft.revision, resolutions: [{ conflict_id: conflict.id, strategy: choice.index === 'all' ? 'retain_all' : 'select',
                  variant_index: choice.index === 'all' ? null : Number(choice.index), reason: choice.reason }],
              }) })); await lists()
            })}>
              <strong>{conflict.entity_name} · {labels[conflict.field] || conflict.field}</strong>
              <label>采用的候选值<select required value={choice.index} disabled={busy || draft.stale} onChange={event => setChoices(previous => ({
                ...previous, [conflict.id]: { ...choice, index: event.target.value },
              }))}><option value="">请选择候选值</option>{conflict.variants.map((variant, index) => <option key={index} value={index}>
                {JSON.stringify(variant.value)} · {variant.sources.map(source => source.sheet + '!' + source.cells.join(',')).join('；')}</option>)}
                {['instrument', 'instrument_function', 'device_function'].includes(conflict.field) && conflict.variants.every(item => typeof item.value === 'string') &&
                  <option value="all">保留全部描述候选</option>}</select></label>
              <label>处理理由<input required value={choice.reason} maxLength={1000} disabled={busy || draft.stale}
                onChange={event => setChoices(previous => ({ ...previous, [conflict.id]: { ...choice, reason: event.target.value } }))} /></label>
              <button disabled={busy || draft.stale}>保存冲突处理</button>
              {draft.resolutions[conflict.id] && <span>已保存，来源与其他候选仍保留。</span>}
            </form>
          })}
          <form onSubmit={event => submit(event, () => draftAction('review', { decision: 'approve', reviewer, note }))}>
            <label>审核人<input required maxLength={100} value={reviewer} onChange={event => setReviewer(event.target.value)} /></label>
            <label>审核意见<input maxLength={2000} value={note} onChange={event => setNote(event.target.value)} /></label>
            <button disabled={busy || draft.blockers.length > 0}>确认审核</button>
            <button type="button" disabled={busy || !reviewer.trim() || !note.trim() || draft.stale}
              onClick={() => void perform(() => draftAction('review', { decision: 'return', reviewer, note }))}>退回草稿</button>
            <button type="button" disabled={busy || draft.status !== 'approved' || draft.blockers.length > 0}
              onClick={() => void perform(async () => {
                const value = await request<Version>(prefix + '/drafts/' + draft.id + '/publish', workspace,
                  { method: 'POST', body: JSON.stringify({ expected_revision: draft.revision }) })
                const sources = await request<{ records: SourceRow[] }>(prefix + '/versions/' + value.id + '/sources', workspace)
                setVersion(value); setVersionSources(sources.records); await lists()
              })}>发布新版本</button>
          </form>
          <details><summary>审核与修改记录（{history.length}）</summary><ol>{history.map(item =>
            <li key={item.id}>{actions[item.action] || item.action} · {new Date(item.created_at).toLocaleString()}</li>)}</ol></details>
        </>}
      </section>
      <section>
        <h2>已发布版本</h2>
        {versions.length === 0 && <p>当前空间尚无发布版本。</p>}
        <label>选择版本<select value={version?.id || ''} disabled={busy} onChange={event => {
          const selectedVersion = event.target.value
          setVersion(null); setVersionSources([])
          if (selectedVersion) void perform(async () => {
            const path = prefix + '/versions/' + selectedVersion
            const [value, sources] = await Promise.all([request<Version>(path, workspace), request<{ records: SourceRow[] }>(path + '/sources', workspace)])
            setVersion(value); setVersionSources(sources.records)
        }) }}><option value="">请选择已发布版本</option>{versions.map(item => <option key={item.id} value={item.id}>版本 {item.number}</option>)}</select></label>
        {version?.snapshot && <div className="published"><h3>版本 {version.number} · 已发布快照</h3>
          <p>审核人：{version.snapshot.review.reviewer}。后续映射或草稿修改不会改写此版本。</p>
          <Count value={version.snapshot.source_summary} />
          <details><summary>类型与实例快照</summary><pre>{JSON.stringify(version.snapshot.ontology, null, 2)}</pre></details>
          {versionSources.length > 0 && <details><summary>查看版本来源（前 20 行）</summary><pre>{JSON.stringify(versionSources, null, 2)}</pre></details>}
          <GraphPanel key={workspace.id + ':' + version.id} workspace={workspace} version={version} onBusy={setGraphBusy} />
          <QueryPanel key={'query:' + workspace.id + ':' + version.id} workspace={workspace} version={version} />
        </div>}
      </section>
    </>}
  </section>
}
