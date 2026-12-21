import { Button } from 'antd'

export function Refresh({ busy, run }: { busy: boolean, run: () => void }) {
  return <Button type="primary" loading={busy} onClick={run}>重新检查</Button>
}
