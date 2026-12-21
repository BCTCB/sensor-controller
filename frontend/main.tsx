import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Refresh } from '@ui'
import { Workflow } from './workflow'
import './style.css'

async function check(path: string) {
  const response = await fetch('/health/' + path, { signal: AbortSignal.timeout(10000) })
  if (!response.ok && response.status !== 503) throw Error()
  return response.json()
}

function App() {
  const [busy, setBusy] = useState(true)
  const [states, setStates] = useState<(boolean | undefined)[]>([])
  async function refresh() {
    setBusy(true)
    const [live, ready] = await Promise.allSettled([check('live'), check('ready')])
    const db = ready.status === 'fulfilled' ? ready.value?.dependencies : undefined
    setStates([live.status === 'fulfilled' ? live.value?.status === 'alive' : undefined,
      db?.postgresql, db?.neo4j])
    setBusy(false)
  }
  useEffect(() => { void refresh() }, [])
  return <><main className="status-card">
    <small>传感器工程台 / 本地联调</small>
    <h1>服务状态</h1>
    <section aria-live="polite">
      {['API 进程', 'PostgreSQL', 'Neo4j'].map((name, i) =>
        <p key={name}>{name}<strong data-ok={!busy && states[i] === true}>
          {busy ? '检查中…' : states[i] === undefined ? '接口无响应' :
            states[i] ? (i ? '已就绪' : '运行中') : '不可用'}
        </strong></p>)}
    </section>
    <Refresh busy={busy} run={refresh} />
  </main><Workflow /></>
}
createRoot(document.getElementById('root')!).render(<App />)
