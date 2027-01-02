import { useEffect, useState } from 'react'
import { listen } from '@tauri-apps/api/event'
import { invoke } from '@tauri-apps/api/core'
import { isDesktop } from '../lib/desktop'
import { api, errorMessage } from '../lib/api'
import type { UpdateChannel, UpdateCheckResult, UpdateNetworkMode, UpdateStatus } from '../lib/types'

const preference = 'qf.autoUpdateCheck'
const channelKey = 'qf.updateChannel'
const networkKey = 'qf.updateNetwork'

function storedNetwork(): UpdateNetworkMode {
  return localStorage.getItem(networkKey) === 'system' ? 'system' : 'direct'
}

function networkPayload(mode: UpdateNetworkMode) {
  return mode === 'system' ? { networkMode: mode } : {}
}

const NETWORK_STAGES: Record<string, string> = { release_list: '发布列表', manifest: '签名清单', manifest_cdn: '官方资产 CDN' }
const NETWORK_ROUTES: Record<string, string> = { direct: '直连', proxy: '已配置代理', unresolved: '代理解析' }
const NETWORK_RESULTS: Record<string, string> = { response: '已响应', http: 'HTTP 异常', timeout: '超时', network_error: '连接失败', dns_error: 'DNS 失败', tls_error: 'TLS 校验失败', proxy_error: '代理连接失败', proxy_config_invalid: '代理配置无效', manifest_untrusted: '重定向或清单来源拒绝', signature_invalid: '签名格式拒绝', signature_mismatch: '签名文件名拒绝' }

function storedChannel(): UpdateChannel {
  const raw = localStorage.getItem(channelKey)
  if (raw === 'preview' || raw === 'stable') return raw
  // Backward compatibility with the previous preview checkbox.
  return localStorage.getItem('qf.preview') === 'yes' ? 'preview' : 'stable'
}

const STATE_LABELS: Record<string, string> = {
  idle: '尚未检查',
  checking: '正在检查',
  available: '发现新版本',
  current: '已是最新版本',
  error: '检查失败',
  confirmed: '已确认报价，等待下载',
  downloading: '正在下载',
  verified: '已通过验签与摘要检查',
  draining: '正在等待任务结束并冻结调度',
  backed_up: '已完成一致备份',
  installing: '正在安装',
  health_check: '正在执行安装后健康检查',
  ready: '更新完成',
  recovery: '需要人工恢复',
}

export function checkOnStartup() {
  if (!isDesktop || localStorage.getItem(preference) !== 'yes') return
  void invoke<boolean>('update_channel')
    .then(async (enabled) => {
      if (!enabled) return
      const channel = storedChannel()
      const result = await api.checkUpdates({ channel, ...networkPayload(storedNetwork()) })
      if (result.state === 'available' && result.offer) {
        window.alert('QuotaForge ' + result.offer.version + ' · 请在设置中查看更新。')
      }
    })
    .catch(() => {
      /* An offline launch must not block the workspace. */
    })
}

export function Updates({ version }: { version: string }) {
  const [enabled, setEnabled] = useState(false)
  const [automatic, setAutomatic] = useState(() => localStorage.getItem(preference) === 'yes')
  const [channel, setChannel] = useState<UpdateChannel>(() => storedChannel())
  const [network, setNetwork] = useState<UpdateNetworkMode>(() => storedNetwork())
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [result, setResult] = useState<UpdateCheckResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [errorText, setErrorText] = useState('')

  useEffect(() => {
    if (isDesktop) {
      void invoke<boolean>('update_channel')
        .then(setEnabled)
        .catch(() => setEnabled(false))
    }
    void api.updatesStatus().then(setStatus).catch(() => setStatus(null))
    if (!isDesktop) return
    const unlisten = listen<string>('qf-update', (event) => setMessage(event.payload))
    return () => {
      void unlisten.then((off) => off())
    }
  }, [])

  function chooseChannel(next: UpdateChannel) {
    if (busy) return
    setChannel(next)
    localStorage.setItem(channelKey, next)
    localStorage.removeItem('qf.preview')
    setResult(null)
    setMessage('')
    setErrorText('')
  }

  function chooseNetwork(next: UpdateNetworkMode) {
    if (busy) return
    setNetwork(next)
    localStorage.setItem(networkKey, next)
    setResult(null)
    setMessage('')
    setErrorText('')
  }

  async function check() {
    setBusy(true)
    setErrorText('')
    setMessage('正在检查更新（最多 36 秒，含有限重试）…')
    try {
      const next = await api.checkUpdates({ channel, ...networkPayload(network) })
      setResult(next)
      if (next.state === 'available' && next.offer) {
        setMessage(`发现新版本 v${next.offer.version}`)
      } else if (next.state === 'current') {
        setMessage(next.notice || '已是最新版本')
      } else if (next.error) {
        setMessage('')
      } else {
        setMessage('')
      }
    } catch (err) {
      setMessage('')
      setErrorText(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function install() {
    if (!result?.offer || !result.install.installAllowed) return
    if (
      !window.confirm(
        '请先保存工作。下载验签后将关闭应用、备份数据库、覆盖安装并重启。运行中的任务会阻止安装。确认下载？',
      )
    ) {
      return
    }
    const offer = result.offer
    setBusy(true)
    setErrorText('')
    try {
      const confirmed = await api.confirmUpdate({ channel, offer })
      const verified = await api.verifyUpdateInstall({
        channel,
        offer,
        confirmationId: confirmed.confirmation.confirmationId,
      })
      if (!verified.allowed) {
        setErrorText(verified.message || '安装前校验未通过，请重新检查更新')
        return
      }
      setMessage('正在下载并验签…')
      const next = await invoke<typeof offer | null>('check_update', {
        install: { version: offer.version, notes: offer.notes, sha256: offer.sha256 },
        preview: channel === 'preview',
      })
      if (next) setMessage(`已提交安装 v${next.version}，应用将在备份完成后退出并重启。`)
    } catch (err) {
      setErrorText(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const capability = result?.install || status?.install
  const installAllowed = Boolean(result?.install.installAllowed && result?.offer)
  const checkedAt = result?.cache.checkedAt || (status?.cache ? String(status.cache.checkedAt || '') : '')
  const releasePage = capability?.releasePage || 'https://github.com/MajorYun/QuotaForge/releases'

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head">
        <h2 className="panel-title">更新</h2>
        <span>v{version}</span>
      </div>
      <div className="space-y-2 px-4 py-3.5 text-xs text-text-muted">
        {enabled ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex items-center gap-1.5">
                更新通道
                <select
                  className="select w-auto py-1 text-[11.5px]"
                  value={channel}
                  disabled={busy}
                  onChange={(e) => chooseChannel(e.target.value as UpdateChannel)}
                  aria-label="更新通道"
                >
                  <option value="stable">正式版（仅稳定版本）</option>
                  <option value="preview">预发布版（候选版本）</option>
                </select>
              </label>
              <span className="badge bg-bg-elev2 text-text-muted">来源：MajorYun/QuotaForge</span>
            </div>
            <label className="flex flex-wrap items-center gap-1.5">
              检查网络方式
              <select className="select w-auto py-1 text-[11.5px]" aria-label="检查网络方式"
                value={network} disabled={busy} onChange={(e) => chooseNetwork(e.target.value as UpdateNetworkMode)}>
                <option value="direct">直接连接（不使用代理）</option>
                <option value="system">系统/HTTPS_PROXY 已配置代理</option>
              </select>
            </label>
            <p className="text-[11px]">仅影响在线检查；未配置代理或命中系统绕过规则时系统方式使用直连。下载安装由桌面签名更新器重新验证，网络方式可能不同。</p>
            <label className="block">
              <input
                type="checkbox"
                checked={automatic}
                onChange={(e) => {
                  setAutomatic(e.target.checked)
                  localStorage.setItem(preference, e.target.checked ? 'yes' : 'no')
                }}
              />{' '}
              启动时检查 GitHub 更新
            </label>
            <button className="btn btn-xs" disabled={busy} onClick={() => void check()}>
              {busy ? '正在处理…' : '检查更新'}
            </button>
            {result && (
              <div className="space-y-1 rounded-[6px] border border-border bg-bg-elev px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-text">状态：{STATE_LABELS[result.state] || result.state}</span>
                  {result.cache.notModified && <span className="badge bg-bg-elev2">304 复用缓存</span>}
                  {result.cache.stale && <span className="badge bg-warn-soft text-warn">缓存过期（仅供显示）</span>}
                </div>
                {result.offer && (
                  <>
                    <div className="font-medium text-text">可用版本 v{result.offer.version}</div>
                    {result.offer.notes && <p className="whitespace-pre-wrap">{result.offer.notes}</p>}
                  </>
                )}
                <div className="text-[11px] text-text-faint">
                  检查时间：{result.observedAt}
                  {checkedAt ? ` · 缓存时间：${checkedAt}` : ''}
                </div>
                <div className="text-[11px] text-text-faint">
                  清单地址：<span className="mono break-all">{result.source.manifestUrl}</span>
                </div>
                {result.network && (
                  <details open={Boolean(result.error)}>
                    <summary className="cursor-pointer text-text">网络诊断（{result.network.mode === 'system' ? '系统代理方式' : '直接连接'}）</summary>
                    <ul className="mt-1 space-y-0.5" aria-label="网络请求尝试">
                      {result.network.attempts.map((attempt, index) => (
                        <li key={index}>
                          {NETWORK_STAGES[attempt.stage] || '请求'} · 第 {attempt.attempt} 次 · {NETWORK_ROUTES[attempt.route] || '未知方式'} ·
                          {' '}{NETWORK_RESULTS[attempt.result] || '其他结果'}{attempt.status ? ` HTTP ${attempt.status}` : ''}
                          {attempt.phase ? ` [${attempt.phase}]` : ''} · {attempt.elapsedMs} ms
                        </li>
                      ))}
                    </ul>
                    <p>请求限时 {result.network.deadlineSeconds} 秒；不记录代理地址、凭据或 CDN 查询参数。</p>
                  </details>
                )}
                {result.error && (
                  <p role="alert" className="text-danger">
                    {result.error.message}
                    {result.error.retryAt ? `（建议恢复时间：${result.error.retryAt}）` : ''}
                    <span className="mono"> [{result.error.code}]</span>
                  </p>
                )}
                {result.cache.stale && result.cache.cachedVersion && (
                  <p className="text-[11px] text-warn">
                    离线缓存版本 v{result.cache.cachedVersion} 仅用于显示，不允许离线安装。
                  </p>
                )}
                {capability && (
                  <p className="text-[11px] leading-relaxed">
                    {installAllowed ? (
                      <span className="text-success">当前构建与报价满足安装条件，需你再次确认后才会下载安装。</span>
                    ) : (
                      <span>
                        无法安装：{result.install.reason || capability.reason}
                        {' · '}
                        <a className="text-accent underline" href={releasePage} target="_blank" rel="noreferrer noopener">
                          打开可信 Release 页面
                        </a>
                      </span>
                    )}
                  </p>
                )}
              </div>
            )}
            {installAllowed && (
              <button className="btn btn-xs btn-primary" disabled={busy} onClick={() => void install()}>
                确认并安装 v{result?.offer?.version}
              </button>
            )}
            {message && (
              <p role="status" className="whitespace-pre-wrap">
                {message}
              </p>
            )}
            {errorText && (
              <p role="alert" className="whitespace-pre-wrap text-danger">
                {errorText}
              </p>
            )}
          </>
        ) : (
          <>
            <p>
              此构建未启用签名更新，请手动下载新版本。
              {capability?.reason ? `（${capability.reason}）` : ''}
            </p>
            <a className="text-accent underline" href={releasePage} target="_blank" rel="noreferrer noopener">
              打开可信 Release 页面
            </a>
          </>
        )}
      </div>
    </section>
  )
}
