import { useEffect, useState, type FormEvent } from 'react'

type Space = { id: string, access_token: string }
type Version = { id: string, number: number, digest: string }
type State = { status: string, attempts: number, queryable: boolean, counts: Record<string, number>, last_error: string | null, retry_after_seconds: number }
type Device = { device_id: string, path: (string | null)[], sensors: { id: string, properties: Record<string, unknown> }[] }
type Search = { version_id: string, total: number, devices: Device[] }
const statuses: Record<string, string> = { published: '已发布，尚未实例化', instantiating: '实例化中', succeeded: '实例化成功', failed: '最近一次实例化失败' }
const errors: Record<string, string> = {
  neo4j_unavailable: '图数据库暂不可用，请恢复服务后重试。', graph_write_failed: '图谱写入失败，可重试并查看实例化状态。',
  graph_inconsistent: '图谱尚不完整，请重新实例化后查询。', snapshot_mismatch: '图谱与发布快照不一致，需要检查存储状态。',
  materialization_in_progress: '已有实例化正在执行，请稍后刷新状态。', materialization_required: '请先成功实例化此版本。',
  query_target_required: '尚未设置查询目标。', revision_changed: '查询目标已更新，请刷新状态后再选择。',
  snapshot_changed: '版本校验值已变化，请重新载入。', attempt_superseded: '此执行已被新的重试接替，请刷新状态。',
  conflicting_module_filters: '请选择模块名称或仅空模块中的一种条件。', query_too_broad: '来源关联过多，请指定设备路径。',
}

export function GraphPanel({ workspace, version, onBusy }: { workspace: Space, version: Version, onBusy: (value: boolean) => void }) {
  const prefix = '/api/workspaces/' + workspace.id
  const versionPath = prefix + '/versions/' + version.id
  const [state, setState] = useState<State | null>(null)
  const [target, setTarget] = useState<{ version_id: string | null, revision: number }>({ version_id: null, revision: 0 })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [system, setSystem] = useState('')
  const [module, setModule] = useState('')
  const [emptyModule, setEmptyModule] = useState(false)
  const [device, setDevice] = useState('')
  const [result, setResult] = useState<Search | null>(null)
  const [offset, setOffset] = useState(0)
  const [sources, setSources] = useState<{ total: number, records: unknown[] } | null>(null)

  async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
    const response = await fetch(path, { ...options, headers: { Authorization: 'Bearer ' + workspace.access_token,
      ...(options.body ? { 'Content-Type': 'application/json' } : {}) } })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw Error(errors[body.detail?.code] || '请求失败，请检查条件及服务状态。')
    }
    return response.json()
  }
  async function refresh() {
    const [a, b] = await Promise.all([request<State>(versionPath + '/materialization'), request<typeof target>(prefix + '/query-target')])
    setState(a); setTarget(b)
  }
  async function perform(work: () => Promise<void>) {
    setBusy(true); onBusy(true); setError('')
    try { await work() } catch (failure) {
      setError(failure instanceof Error ? failure.message : '操作失败。')
      await refresh().catch(() => {})
    } finally { setBusy(false); onBusy(false) }
  }
  useEffect(() => {
    const controller = new AbortController()
    Promise.all([request<State>(versionPath + '/materialization', { signal: controller.signal }),
      request<typeof target>(prefix + '/query-target', { signal: controller.signal })])
      .then(([a, b]) => { setState(a); setTarget(b) })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
    return () => { controller.abort(); onBusy(false) }
  }, [workspace.id, version.id])

  async function search(start: number) {
    const query = new URLSearchParams({ offset: String(start), limit: '50' })
    if (system.trim()) query.set('system', system.trim())
    if (emptyModule) query.set('module_is_null', 'true')
    else if (module.trim()) query.set('module', module.trim())
    if (device.trim()) query.set('device', device.trim())
    const value = await request<Search>(versionPath + '/graph/devices?' + query)
    if (value.version_id !== version.id) throw Error('返回版本与当前查看版本不一致，请重试。')
    setResult(value); setOffset(start); setSources(null)
  }
  function submit(event: FormEvent) { event.preventDefault(); void perform(() => search(0)) }

  return <section className="graph-panel" aria-label="图谱实例化与查询">
    <h3>图谱实例化与查询 · 版本 {version.number}</h3>
    {error && <div role="alert" className="error">{error}</div>}
    <p role="status">图谱状态：{state ? statuses[state.status] : '读取状态中…'}；执行次数 {state?.attempts ?? 0}</p>
    {state?.status === 'failed' && state.queryable && <p>上次成功的图谱已保留，重试不会改写发布快照。</p>}
    <div className="graph-actions">
      <button disabled={busy || !state || (state.status === 'instantiating' && state.retry_after_seconds > 0)}
        onClick={() => void perform(async () => {
          setState(await request<State>(versionPath + '/instantiate', { method: 'POST', body: JSON.stringify({ expected_digest: version.digest }) }))
          await refresh()
        })}>实例化到 Neo4j</button>
      <button disabled={busy} onClick={() => void perform(refresh)}>刷新图谱状态</button>
      <button disabled={busy || state?.status !== 'succeeded'} onClick={() => void perform(async () => {
        setTarget(await request<typeof target>(prefix + '/query-target', { method: 'PUT',
          body: JSON.stringify({ version_id: version.id, expected_revision: target.revision }) }))
      })}>设为查询目标</button>
    </div>
    <p>{target.version_id === version.id ? '当前版本已设为查询目标。' : target.version_id ? '查询目标当前为其他版本。' : '尚未选择查询目标。'}</p>
    {state?.queryable && <>
      <p className="counts">完整设备 {state.counts.device_count} · 有测点设备 {state.counts.associated_device_count} ·
        测点 {state.counts.sensor_count} · HAS_SENSOR {state.counts.has_sensor_count}</p>
      <form onSubmit={submit}>
        <label>查询系统<input value={system} onChange={event => setSystem(event.target.value)} /></label>
        <label>查询模块<input value={module} disabled={emptyModule} onChange={event => setModule(event.target.value)} /></label>
        <label className="checkbox"><input type="checkbox" checked={emptyModule} onChange={event => setEmptyModule(event.target.checked)} />仅空模块</label>
        <label>查询设备<input value={device} onChange={event => setDevice(event.target.value)} /></label>
        <button disabled={busy}>查询当前版本测点</button>
      </form>
      {result && <>
        <p>当前查看版本共匹配 {result.total} 个设备路径；同名设备分别展示，每页最多 50 条。</p>
        <div className="table-scroll"><table><thead><tr><th>完整设备路径</th><th>测点与配置</th><th>来源</th></tr></thead>
          <tbody>{result.devices.map(row => <tr key={row.device_id}><td>{row.path.map(item => item ?? '（空模块）').join(' / ')}</td>
            <td>{row.sensors.length ? row.sensors.map(sensor => <div key={sensor.id}>
              <strong>{sensor.id}</strong><details><summary>查看测点配置</summary><pre>{JSON.stringify(sensor.properties, null, 2)}</pre></details>
              <button disabled={busy} onClick={() => void perform(async () => {
                setSources(await request(versionPath + '/graph/sources?' + new URLSearchParams({ sensor_id: sensor.id, device_id: row.device_id })))
              })}>查看测点 {sensor.id} 来源</button>
            </div>) : '无测点 ID'}</td><td><button disabled={busy} onClick={() => void perform(async () => {
              setSources(await request(versionPath + '/graph/sources?' + new URLSearchParams({ device_id: row.device_id })))
            })}>查看设备来源</button></td></tr>)}</tbody></table></div>
        <button disabled={busy || offset === 0} onClick={() => void perform(() => search(Math.max(0, offset - 50)))}>上一页设备</button>{' '}
        <button disabled={busy || offset + result.devices.length >= result.total} onClick={() => void perform(() => search(offset + 50))}>下一页设备</button>
      </>}
      {sources && <details open><summary>图谱反查来源：共 {sources.total} 行，预览前 20 行</summary><pre>{JSON.stringify(sources.records, null, 2)}</pre></details>}
    </>}
  </section>
}
