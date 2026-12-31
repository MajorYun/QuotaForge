import { useEffect, useState } from 'react'
import { listen } from '@tauri-apps/api/event'
import { invoke } from '@tauri-apps/api/core'
import { isDesktop } from '../lib/desktop'

const preference = 'qf.autoUpdateCheck'

type Offer = { version: string, notes: string, sha256: string }
const previewKey = 'qf.preview'
const isPreview = () => localStorage.getItem(previewKey) === 'yes'

export function checkOnStartup() {
  if (!isDesktop || localStorage.getItem(preference) !== 'yes') return
  void invoke<boolean>('update_channel').then(async enabled => {
    if (!enabled) return
    const version = await invoke<Offer | null>('check_update', { install: null, preview: isPreview() })
    if (version) window.alert("QuotaForge " + version.version + " · 请在设置中查看更新。")
  }).catch(() => { /* An offline launch must not block the workspace. */ })
}

export function Updates({ version }: { version: string }) {
  const [enabled, setEnabled] = useState(false)
  const [automatic, setAutomatic] = useState(() => localStorage.getItem(preference) === 'yes')
  const [available, setAvailable] = useState<Offer | null>(null)
  const [preview, setPreview] = useState(isPreview)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (isDesktop) void invoke<boolean>('update_channel').then(setEnabled).catch(() => setEnabled(false))
    if (!isDesktop) return
    const unlisten = listen<string>('qf-update', event => setMessage(event.payload))
    return () => { void unlisten.then(off => off()) }
  }, [])

  async function check(install: Offer | null) {
    if (install && !window.confirm('请先保存工作。下载验签后将关闭应用、备份数据库、覆盖安装并重启。运行中的任务会阻止安装。确认下载？')) return
    setBusy(true)
    setAvailable(null)
    setMessage('正在连接更新服务…')
    try {
      const next = await invoke<Offer | null>('check_update', { install, preview })
      setAvailable(next)
      setMessage(next ? '' : '已是最新版本')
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
          <label className="block">
            <input type="checkbox" disabled={busy} checked={preview} onChange={e => {
              setPreview(e.target.checked)
              localStorage.setItem(previewKey, e.target.checked ? 'yes' : 'no')
              setAvailable(null)
              setMessage('')
            }} /> 包含预发布版本
          </label>
          <button className="btn btn-xs" disabled={busy} onClick={() => void check(null)}>检查更新</button>
          {available && <button className="btn btn-xs btn-primary ml-2" disabled={busy}
            onClick={() => void check(available)}>下载并安装 v{available.version}</button>}
          {available && <p className="whitespace-pre-wrap">{available.notes}</p>}
          <p role="status">{message}</p>
        </> : <p>此构建未启用签名更新，请手动下载新版本。</p>}
      </div>
    </section>
  )
}
