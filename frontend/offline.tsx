export function Refresh({ busy, run }: { busy: boolean, run: () => void }) {
  return <button disabled={busy} onClick={run}>重新检查（离线版）</button>
}
