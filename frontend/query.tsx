import { useEffect, useRef, useState } from 'react'

type Workspace = { id: string, access_token: string }
type Version = { id: string, number: number, digest: string }
type Path = { device_id: string, path: (string | null)[] }
type Parameter = { id: string, properties: Record<string, unknown> }
type Options = { version_id: string, digest: string, systems: string[], devices: Path[] }
type Run = { id: string, seed: number, tick: number, status: string }
type Reading = { value: number | null, observed_at: string, quality: string, is_simulated: boolean }
type Comparison = { status: string, level: string | null, exceedance: number | null,
  thresholds: Record<string, number | null> | null, state_label: string | null }
type Result = { version_id: string, version_number: number, run_id: string, status: string, is_simulated: boolean,
  device: Path | null, readings: { sensor_id: string, parameter: unknown, unit: unknown, properties: Record<string, unknown>,
    reading: Reading | null, stale: boolean, comparison: Comparison, source_refs: unknown }[],
  source_records: { source: { sheet: string, row: number }, cells: unknown }[],
  provenance: { source: { path: string, sha256: string }, snapshot_digest: string } }

const messages: Record<string, string> = {
  materialization_required: '请先将此版本实例化，再刷新查询选项。', graph_inconsistent: '图谱与发布版本不一致，请检查实例化状态。',
  neo4j_unavailable: '图谱服务暂不可用，请恢复后重试。', database_unavailable: '运行数据服务暂不可用，请恢复后重试。',
  simulation_config_mismatch: '模拟运行配置与此版本图谱不一致，请检查数据或新建运行。',
  sensor_not_on_selected_device: '此参数不属于选定设备路径，请重新选择。', snapshot_changed: '版本校验失败，请重新载入此版本。',
  query_too_broad: '候选或来源过多，请缩小查询范围。', resource_not_found: '此版本中没有选定的运行，请刷新并重新选择。',
  unknown_sensor: '此运行不包含选定测点。', invalid_simulation_value: '请输入有限数字，最多 8 位小数。',
  switch_value_must_be_zero_or_one: '开关量只能注入 0 或 1。',
}
const statuses: Record<string, string> = {
  no_reading: '暂无读数', reading_missing: '本次读数缺测', reading_bad: '本次读数质量不良，未比较阈值',
  stale: '读数已过期，未比较阈值', thresholds_missing: '未配置阈值', configuration_missing: '必要配置不足',
  configuration_invalid: '配置无效', signal_type_missing: '信号类型未配置', switch_logic_missing: '开关逻辑未配置',
  switch_value_invalid: '开关量读数无效', within_configured_limits: '未超出已配置的限值',
}
const levels: Record<string, string> = { LL: '低低限', L: '低限', H: '高限', HH: '高高限' }
const thresholdFields = { LL: 'alarm_ll', L: 'alarm_l', H: 'alarm_h', HH: 'alarm_hh' }
function text(value: unknown, empty = '未配置'): string {
  return value === null || value === undefined || value === '' ? empty : Array.isArray(value) ? value.map(item => text(item)).join(' / ') : String(value)
}
function pathLabel(item: Path) { return item.path.map(value => value ?? '（空模块）').join(' / ') }

export function QueryPanel({ workspace, version }: { workspace: Workspace, version: Version }) {
  const versionPath = '/api/workspaces/' + workspace.id + '/versions/' + version.id
  const [lifetime] = useState(() => new AbortController())
  const pending = useRef<AbortController | null>(null)
  const [reload, setReload] = useState(0)
  const [options, setOptions] = useState<Options | null>(null)
  const [runs, setRuns] = useState<Run[]>([])
  const [runId, setRunId] = useState('')
  const [seed, setSeed] = useState('0')
  const [system, setSystem] = useState('')
  const [device, setDevice] = useState('')
  const [pathId, setPathId] = useState('')
  const [parameters, setParameters] = useState<Parameter[]>([])
  const [sensorId, setSensorId] = useState('')
  const [validity, setValidity] = useState('15')
  const [value, setValue] = useState('')
  const [quality, setQuality] = useState('good')
  const [loading, setLoading] = useState(false)
  const [loadingParameters, setLoadingParameters] = useState(false)
  const [querying, setQuerying] = useState(false)
  const [mutating, setMutating] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Result | null>(null)
  const candidates = (options?.devices || []).filter(item => item.path[2] === system && item.path[4] === device)
  const selectedPath = candidates.length === 1 ? candidates[0] : candidates.find(item => item.device_id === pathId)
  const devices = [...new Set((options?.devices || []).filter(item => item.path[2] === system).map(item => item.path[4] as string))].sort()
  const selectedParameter = parameters.find(item => item.id === sensorId)

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await fetch(path, { ...init, signal: init.signal || lifetime.signal,
      headers: { Authorization: 'Bearer ' + workspace.access_token, ...(init.body ? { 'Content-Type': 'application/json' } : {}) } })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw Error(messages[body.detail?.code] || '请求未完成，请检查输入及服务状态后重试。')
    }
    return response.json()
  }
  function clearResult() {
    pending.current?.abort(); pending.current = null
    setResult(null); setQuerying(false); setError('')
  }
  useEffect(() => () => { lifetime.abort(); pending.current?.abort() }, [lifetime])
  useEffect(() => {
    const controller = new AbortController()
    clearResult(); setOptions(null); setSystem(''); setDevice(''); setPathId(''); setParameters([]); setSensorId('')
    setLoading(true)
    request<{ queryable: boolean }>(versionPath + '/materialization', { signal: controller.signal })
      .then(state => state.queryable ? Promise.all([request<Options>(versionPath + '/query-options', { signal: controller.signal }),
        request<{ runs: Run[] }>(versionPath + '/simulation-runs?limit=100', { signal: controller.signal })]) : null)
      .then(dataAndList => {
        if (controller.signal.aborted) return
        if (!dataAndList) { setRuns([]); setRunId(''); return }
        const [data, list] = dataAndList
        if (data.version_id !== version.id || data.digest !== version.digest) throw Error('查询选项版本不匹配，请重新载入。')
        setOptions(data); setRuns(list.runs)
        setRunId(previous => list.runs.some(item => item.id === previous) ? previous : '')
      }).catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [workspace.id, version.id, reload])
  useEffect(() => {
    const controller = new AbortController()
    clearResult(); setParameters([]); setSensorId(''); setLoadingParameters(false)
    if (!selectedPath) return () => controller.abort()
    setLoadingParameters(true)
    request<{ version_id: string, devices: { sensors: Parameter[] }[] }>(versionPath + '/graph/devices?' +
      new URLSearchParams({ device_id: selectedPath.device_id, limit: '1' }), { signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return
        if (data.version_id !== version.id || data.devices.length !== 1) throw Error('设备路径已变化，请刷新选项。')
        setParameters(data.devices[0].sensors)
      }).catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
      .finally(() => { if (!controller.signal.aborted) setLoadingParameters(false) })
    return () => controller.abort()
  }, [selectedPath?.device_id, workspace.id, version.id])

  async function query() {
    if (!selectedPath || !sensorId || !runId) return
    if (!Number.isInteger(Number(validity)) || Number(validity) < 0 || Number(validity) > 86400 || validity === '') {
      setError('读数有效期须为 0 至 86400 秒的整数。'); return
    }
    clearResult()
    const controller = new AbortController(); pending.current = controller; setQuerying(true)
    try {
      const data = await request<Result>(versionPath + '/query', { method: 'POST', signal: controller.signal, body: JSON.stringify({
        run_id: runId, system, device, device_id: selectedPath.device_id, sensor_ids: [sensorId], expected_digest: version.digest,
        stale_after_seconds: Number(validity),
      }) })
      if (controller.signal.aborted || lifetime.signal.aborted) return
      if (data.version_id !== version.id || data.run_id !== runId) throw Error('返回的版本或运行不匹配，请重新选择。')
      setResult(data)
    } catch (failure) {
      if (!controller.signal.aborted && !lifetime.signal.aborted) setError(failure instanceof Error ? failure.message : '查询失败。')
    } finally { if (pending.current === controller) { pending.current = null; setQuerying(false) } }
  }

  async function createRun() {
    setMutating(true); clearResult()
    try {
      const run = await request<Run>(versionPath + '/simulation-runs', { method: 'POST', body: JSON.stringify({ seed: Number(seed) }) })
      if (!lifetime.signal.aborted) { setRuns(previous => [run, ...previous]); setRunId(run.id) }
    } catch (failure) { if (!lifetime.signal.aborted) setError(failure instanceof Error ? failure.message : '创建运行失败。') }
    finally { if (!lifetime.signal.aborted) setMutating(false) }
  }
  async function inject() {
    if (!runId || !sensorId) return
    const number = quality === 'missing' || value === '' ? null : Number(value)
    if (number !== null && !Number.isFinite(number)) { setError('请输入有限数字。'); return }
    setMutating(true); clearResult()
    try {
      await request(versionPath + '/simulation-runs/' + runId + '/readings', { method: 'POST', body: JSON.stringify({
        readings: [{ sensor_id: sensorId, value: number, quality }],
      }) })
      if (!lifetime.signal.aborted) await query()
    } catch (failure) { if (!lifetime.signal.aborted) setError(failure instanceof Error ? failure.message : '模拟注入失败。') }
    finally { if (!lifetime.signal.aborted) setMutating(false) }
  }

  const disabled = loading || mutating
  const canQuery = !!selectedPath && !!sensorId && !!runId && !loadingParameters && !disabled
  return <section className="demo-query" aria-label="模拟读数联调">
    <h3>模拟读数联调 · 版本 {version.number}</h3>
    <p>选择系统、设备路径和参数，读取模拟数据及该发布版本的配置。可手动注入读数进行演示。</p>
    {error && <div role="alert" className="error">{error}</div>}
    <button disabled={disabled} onClick={() => setReload(previous => previous + 1)}>刷新查询选项</button>
    {!loading && !options && !error && <p>请先完成图谱实例化，再刷新查询选项。</p>}
    <form onSubmit={event => { event.preventDefault(); void createRun() }}>
      <label>模拟种子<input type="number" min={-2147483648} max={2147483647} step="1" required value={seed}
        disabled={disabled} onChange={event => setSeed(event.target.value)} /></label>
      <button disabled={disabled || !options}>创建模拟运行</button>
      <label>模拟运行<select value={runId} disabled={disabled} onChange={event => { clearResult(); setRunId(event.target.value) }}>
        <option value="">请选择此版本的模拟运行</option>{runs.map(run => <option key={run.id} value={run.id}>
          {run.id.slice(0, 8)} · 种子 {run.seed} · 自动采样批次 {run.tick}</option>)}</select></label>
    </form>
    <div className="query-selectors">
      <label>查询系统选择<select value={system} disabled={disabled || !options} onChange={event => {
        clearResult(); setSystem(event.target.value); setDevice(''); setPathId('')
      }}><option value="">请选择系统</option>{options?.systems.map(name => <option key={name}>{name}</option>)}</select></label>
      <label>查询设备选择<select value={device} disabled={disabled || !system} onChange={event => {
        clearResult(); setDevice(event.target.value); setPathId('')
      }}><option value="">请选择设备</option>{devices.map(name => <option key={name}>{name}</option>)}</select></label>
      {candidates.length > 1 && <label>设备路径<select required value={pathId} disabled={disabled} onChange={event => {
        clearResult(); setPathId(event.target.value)
      }}><option value="">同名设备有 {candidates.length} 条路径，请选择</option>{candidates.map(item =>
          <option key={item.device_id} value={item.device_id}>{pathLabel(item)}</option>)}</select></label>}
      <label>查询参数选择<select value={sensorId} disabled={disabled || !selectedPath || loadingParameters} onChange={event => {
        clearResult(); setSensorId(event.target.value)
      }}><option value="">{loadingParameters ? '读取参数中…' : '请选择参数'}</option>{parameters.map(item =>
        <option key={item.id} value={item.id}>{text(item.properties.instrument, item.id)} · {item.id}</option>)}</select></label>
      <label>读数有效期（秒）<input type="number" min="0" max="86400" step="1" value={validity} disabled={disabled}
        onChange={event => { clearResult(); setValidity(event.target.value) }} /></label>
    </div>
    {candidates.length > 1 && !selectedPath && <p role="status">找到 {candidates.length} 条同名设备路径，请选定一条后查询。</p>}
    {selectedPath && <p className="selected-path">选定路径：{pathLabel(selectedPath)}</p>}
    {selectedPath && !loadingParameters && parameters.length === 0 && <p>该设备没有关联测点，可在图谱区域查看设备来源。</p>}
    <button disabled={!canQuery || querying} onClick={() => void query()}>{querying ? '查询中…' : '查询模拟读数'}</button>
    <form onSubmit={event => { event.preventDefault(); void inject() }}>
      <label>模拟读数<input type="number" step="any" required={quality === 'good'} value={value}
        disabled={!canQuery || quality === 'missing' || querying} onChange={event => setValue(event.target.value)} /></label>
      <label>读数质量<select value={quality} disabled={!canQuery || querying} onChange={event => setQuality(event.target.value)}>
        <option value="good">有效模拟值</option><option value="missing">模拟缺测</option><option value="bad">模拟坏质量</option></select></label>
      <button disabled={!canQuery || querying || (quality === 'good' && value === '')}>注入模拟读数</button>
      {selectedParameter && <span>单位：{text(selectedParameter.properties.unit_name)}</span>}
    </form>
    {result && <section aria-label="模拟查询结果" className="query-result" aria-live="polite">
      <h4>查询结果 · 模拟数据</h4><p>发布版本 {result.version_number} · 模拟运行 {result.run_id.slice(0, 8)}</p>
      {result.status === 'needs_path' && <p>需要重新选定设备路径，未合并候选结果。</p>}
      {result.status === 'device_not_found' && <p>未找到符合条件的设备。</p>}
      {result.status === 'no_sensors' && <p>选定路径没有测点。</p>}
      {result.readings.map(item => {
        const comparison = item.comparison
        const unit = text(item.unit, '')
        return <article key={item.sensor_id}>
          <h4>{text(item.parameter, item.sensor_id)} · {item.sensor_id}</h4>
          <dl className="reading-values">
            <dt>读数</dt><dd><output aria-label="查询读数">{text(item.reading?.value, '—')} {unit}</output></dd>
            <dt>采集时间</dt><dd>{item.reading?.observed_at || '暂无采集时间'}</dd>
            <dt>质量</dt><dd>{item.reading?.quality || '暂无读数'}{item.stale ? ' · 已过期' : ''}</dd>
          </dl>
          <p className="comparison" role="status">{comparison.status === 'exceeded' && comparison.level
            ? `${levels[comparison.level]} ${comparison.thresholds?.[comparison.level]} ${unit}，超出 ${comparison.exceedance} ${unit}`
            : comparison.status === 'switch_state' ? `开关状态：${comparison.state_label}` : statuses[comparison.status] || comparison.status}</p>
          {['模拟量', 'analog'].includes(String(item.properties.signal_type)) && <div className="table-scroll"><table>
            <caption>发布配置中的阈值</caption><thead><tr>{Object.keys(levels).map(level => <th key={level}>{levels[level]} {level}</th>)}</tr></thead>
            <tbody><tr>{Object.entries(thresholdFields).map(([level, field]) => <td key={level}>{text(item.properties[field])} {item.properties[field] == null ? '' : unit}</td>)}</tr></tbody>
          </table></div>}
          <details><summary>查看参数配置与来源引用</summary><pre>{JSON.stringify({ properties: item.properties, sources: item.source_refs }, null, 2)}</pre></details>
        </article>
      })}
      {result.source_records.length > 0 && <details><summary>查看台账来源（{result.source_records.length} 行）</summary>
        <p>文件：{result.provenance.source.path}</p>
        <p className="source-digest">文件校验值：{result.provenance.source.sha256}</p>
        {result.source_records.map(record => <details key={record.source.sheet + ':' + record.source.row}>
          <summary>{record.source.sheet} · 第 {record.source.row} 行</summary><pre>{JSON.stringify(record.cells, null, 2)}</pre></details>)}
      </details>}
    </section>}
  </section>
}
