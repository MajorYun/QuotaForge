import { useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { isDesktop } from '../lib/desktop'

const preference = 'qf.autoUpdateCheck'

export function checkOnStartup() {
  if (!isDesktop || localStorage.getItem(preference) !== 'yes') return
  void invoke<boolean>('update_channel').then(async enabled => {
    if (!enabled) return
    const version = await invoke<string | null>('check_update', { install: null })
    if (version) window.alert("QuotaForge " + version + " · 请在设置中查看更新。")
  }).catch(() => { /* An offline launch must not block the workspace. */ })
}

export function Updates({ version }: { version: string }) {
  const [enabled, setEnabled] = useState(false)
  const [automatic, setAutomatic] = useState(() => localStorage.getItem(preference) === 'yes')
  const [available, setAvailable] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (isDesktop) void invoke<boolean>('update_channel').then(setEnabled).catch(() => setEnabled(false))
  }, [])

  async function check(install: string | null) {
    if (install && !window.confirm('更新将关闭应用。请先保存工作并停止正在执行的任务。确认安装？')) return
    setBusy(true)
    setAvailable(null)
    setMessage('')
    try {
      const next = await invoke<string | null>('check_update', { install })
      setAvailable(next)
      if (!next) setMessage('已是最新版本')
    } catch (error) {
      setMessage(String(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head"><h2 className="panel-title">更新</h2><span>v{version}</span></div>
      <div className="space-y-2 px-4 py-3.5 text-xs text-text-muted">
        {enabled ? <>
          <label className="block">
            <input type="checkbox" checked={automatic} onChange={e => {
              setAutomatic(e.target.checked)
              localStorage.setItem(preference, e.target.checked ? 'yes' : 'no')
            }} /> 启动时检查 GitHub 更新
          </label>
          <button className="btn btn-xs" disabled={busy} onClick={() => void check(null)}>检查更新</button>
          {available && <button className="btn btn-xs btn-primary ml-2" disabled={busy}
            onClick={() => void check(available)}>验证签名并安装 v{available}</button>}
          <p role="status">{busy ? '正在连接更新服务…' : message}</p>
        </> : <p>此构建未启用签名更新，请手动下载新版本。</p>}
      </div>
    </section>
  )
}
