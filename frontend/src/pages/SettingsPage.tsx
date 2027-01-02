import { Updates } from '../components/Updates'
import { BudgetPanel } from '../components/BudgetPanel'
import { LegacyAuthorizationPanel } from '../components/layout/LegacyAuthorizationPanel'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import clsx from 'clsx'
import {
  Activity,
  Cable,
  Check,
  ClipboardList,
  FolderOpen,
  Gauge,
  Info,
  Laptop,
  Monitor,
  Moon,
  Palette,
  RefreshCw,
  Save,
  ShieldCheck,
  Sun,
  TerminalSquare,
  TriangleAlert,
} from 'lucide-react'
import { useSettings, useUpdateSettings } from '../lib/queries'
import { useAppState, type ThemeMode } from '../lib/store'
import { errorMessage } from '../lib/api'
import { isDesktop, revealPath } from '../lib/desktop'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock, QuotaBar } from '../components/ui/primitives'
import { ConfirmDialog } from '../components/ui/Modal'
import { CopyButton } from '../components/CopyButton'
import { middleTruncate } from '../lib/format'

type CategoryKey = 'appearance' | 'scheduling' | 'workspace' | 'diagnostics' | 'security' | 'about'

const CATEGORIES: Array<{ key: CategoryKey; label: string; icon: typeof Palette; hint: string }> = [
  { key: 'appearance', label: '外观', icon: Palette, hint: '主题、动效与语言' },
  { key: 'scheduling', label: '调度与审批', icon: Gauge, hint: '并发、验证超时与合并审批' },
  { key: 'workspace', label: '工作区', icon: FolderOpen, hint: '本地目录与运行参数' },
  { key: 'diagnostics', label: '日志与诊断', icon: TerminalSquare, hint: '日志级别与后端状态' },
  { key: 'security', label: '连接与安全', icon: ShieldCheck, hint: '凭据存储与账号入口' },
  { key: 'about', label: '关于与更新', icon: Info, hint: '版本信息与更新状态' },
]

const THEME_OPTIONS: Array<{ key: ThemeMode; label: string; description: string; icon: typeof Sun }> = [
  { key: 'dark', label: '深色', description: '石墨灰底与低饱和蓝紫强调色，适合长时间专注。', icon: Moon },
  { key: 'light', label: '浅色', description: '中性灰白层次，适合明亮环境与打印前校对。', icon: Sun },
  { key: 'system', label: '跟随系统', description: '随 Windows 的浅色 / 深色设置自动切换。', icon: Monitor },
]

function ReadonlyRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-border/70 px-4 py-2.5 last:border-b-0">
      <span className="shrink-0 text-[12px] text-text-muted">{label}</span>
      <span className="mono min-w-0 truncate text-right text-[11.5px] text-text" title={value}>{value}</span>
    </div>
  )
}

export function SettingsPage() {
  const {
    themeMode,
    resolvedTheme,
    setThemeMode,
    reduceMotion,
    setReduceMotion,
    toast,
    wsStatus,
  } = useAppState()
  const navigate = useNavigate()
  const settingsQuery = useSettings()
  const updateSettings = useUpdateSettings()

  const [startup, setStartup] = useState<boolean | null>(null)
  const [notify, setNotify] = useState(() => localStorage.getItem('qf.notify') === 'yes')
  async function updateStartup(enabled: boolean | null) {
    try {
      const { invoke } = await import('@tauri-apps/api/core')
      setStartup(await invoke<boolean>('startup_enabled', { enabled }))
    } catch (err) {
      if (enabled !== null) toast('error', '开机启动设置失败', errorMessage(err))
    }
  }
  useEffect(() => {
    if (isDesktop) void updateStartup(null)
  }, [])
  const [category, setCategory] = useState<CategoryKey>('appearance')
  const [maxParallel, setMaxParallel] = useState('2')
  const [approvalRequired, setApprovalRequired] = useState(true)
  const [verifyTimeout, setVerifyTimeout] = useState('120')
  const [logLevel, setLogLevel] = useState('INFO')
  const [closeBehavior, setCloseBehavior] = useState<'exit' | 'tray'>('exit')
  const [closeSaving, setCloseSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [confirmAutoMerge, setConfirmAutoMerge] = useState(false)
  const [confirmLog, setConfirmLog] = useState<string | null>(null)

  const data = settingsQuery.data
  const runtime = data?.runtime
  const staticInfo = data?.static

  useEffect(() => {
    if (!runtime) return
    setMaxParallel(String(runtime.max_parallel ?? 2))
    setApprovalRequired(runtime.require_merge_approval !== false)
    setVerifyTimeout(String(runtime.verify_timeout_seconds ?? 120))
    setLogLevel(runtime.log_level || 'INFO')
    setCloseBehavior(runtime.close_behavior === 'tray' ? 'tray' : 'exit')
  }, [runtime])

  const applyTheme = async (mode: ThemeMode) => {
    setThemeMode(mode)
    try {
      await updateSettings.mutateAsync({ theme: mode === 'system' ? resolvedTheme : mode })
    } catch {
      // Theme preference is stored locally and still applies; backend sync is best-effort.
    }
  }

  const changeCloseBehavior = async (next: 'exit' | 'tray') => {
    if (next === closeBehavior || closeSaving) return
    setCloseSaving(true)
    try {
      await updateSettings.mutateAsync({ close_behavior: next })
      setCloseBehavior(next)
      toast(
        'success',
        '关闭窗口行为已更新',
        next === 'tray'
          ? '关闭窗口将隐藏到系统托盘；授权与任务时钟继续运行，托盘不可用时会保持窗口可见。'
          : '关闭窗口将退出应用（默认行为）。',
      )
    } catch (err) {
      toast('error', '保存关闭行为失败', errorMessage(err))
    } finally {
      setCloseSaving(false)
    }
  }

  const patchScheduling = async (payload: Record<string, unknown>) => {
    setSaveError(null)
    try {
      await updateSettings.mutateAsync(payload)
      toast('success', '运行时设置已保存', '新设置会立即影响调度器与之后的任务。')
    } catch (err) {
      setSaveError(errorMessage(err))
      toast('error', '保存设置失败', errorMessage(err))
    }
  }

  const requestSaveScheduling = () => {
    setSaveError(null)
    const parallel = Number(maxParallel)
    if (!Number.isInteger(parallel) || parallel < 1 || parallel > 8) {
      setSaveError('最大并行任务数必须是 1–8 的整数')
      return
    }
    const timeout = Number(verifyTimeout)
    if (!Number.isInteger(timeout) || timeout < 5 || timeout > 3600) {
      setSaveError('验证命令超时必须是 5–3600 秒的整数')
      return
    }
    if (!approvalRequired && runtime?.require_merge_approval !== false) {
      setConfirmAutoMerge(true)
      return
    }
    void patchScheduling({ max_parallel: parallel, require_merge_approval: approvalRequired, verify_timeout_seconds: timeout })
  }

  const openFolder = async (path: string) => {
    const ok = await revealPath(path)
    if (!ok) toast('info', isDesktop ? '无法打开资源管理器' : '请在桌面应用中打开本地目录', '可复制路径后手动打开。')
  }

  if (settingsQuery.isLoading) return <LoadingBlock label="正在读取应用设置…" rows={5} />
  if (settingsQuery.isError || !data || !staticInfo || !runtime) {
    return <ErrorState title="无法读取设置" message={errorMessage(settingsQuery.error)} onRetry={() => void settingsQuery.refetch()} />
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 border-b border-border px-5 py-3">
        <h1 className="text-[18px] font-semibold tracking-[-0.02em] text-text">设置</h1>
        <p className="mt-0.5 text-[12px] text-text-muted">按类别分组管理，修改即写入本地后端；危险操作会先说明影响并请求确认。</p>
      </div>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <nav className="w-[204px] shrink-0 overflow-y-auto border-r border-border bg-bg-elev p-2" aria-label="设置分类">
          {CATEGORIES.map((item) => {
            const Icon = item.icon
            const selected = category === item.key
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setCategory(item.key)}
                className={clsx(
                  'mb-0.5 flex w-full items-start gap-2.5 rounded-[6px] px-2.5 py-2 text-left transition-colors duration-150',
                  selected ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                )}
                aria-current={selected ? 'page' : undefined}
              >
                <Icon size={15} strokeWidth={1.85} className={clsx('mt-0.5 shrink-0', selected ? 'text-accent-strong' : 'text-text-faint')} />
                <span className="min-w-0">
                  <span className="block text-[12.5px] font-medium">{item.label}</span>
                  <span className="mt-0.5 block truncate text-[10.5px] text-text-faint">{item.hint}</span>
                </span>
              </button>
            )
          })}
          <div className="mt-3 rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[10.5px] leading-relaxed text-text-faint">
            QuotaForge v{staticInfo.version}
            <br />
            本地优先 · 数据保存在此电脑
          </div>
        </nav>

        <div className="scroll-area min-w-0 flex-1">
          <div className="mx-auto max-w-[780px] px-6 py-5">
            {category === 'appearance' && (
              <div className="space-y-4">
                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">主题</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">默认深色；切换即时生效，并在下次启动时恢复。</p>
                    </div>
                    <span className="text-[11px] text-text-faint">当前显示为{resolvedTheme === 'dark' ? '深色' : '浅色'}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-3 px-4 py-4">
                    {THEME_OPTIONS.map((option) => {
                      const Icon = option.icon
                      const active = themeMode === option.key
                      return (
                        <button
                          key={option.key}
                          type="button"
                          onClick={() => void applyTheme(option.key)}
                          aria-pressed={active}
                          className={clsx(
                            'rounded-[8px] border p-3 text-left transition-colors duration-150',
                            active ? 'border-accent bg-accent-soft' : 'border-border bg-bg hover:border-border-strong hover:bg-bg-hover',
                          )}
                        >
                          <div className="flex items-center justify-between">
                            <span className={clsx('flex h-7 w-7 items-center justify-center rounded-[6px] border border-border bg-bg-elev2', active ? 'text-accent-strong' : 'text-text-muted')}>
                              <Icon size={14} />
                            </span>
                            {active && <Check size={14} className="text-accent-strong" />}
                          </div>
                          <div className="mt-2.5 text-[12.5px] font-semibold text-text">{option.label}</div>
                          <div className="mt-1 text-[11px] leading-relaxed text-text-muted">{option.description}</div>
                        </button>
                      )
                    })}
                  </div>
                  <div className="border-t border-border px-4 py-2.5 text-[11.5px] leading-relaxed text-text-faint">
                    当前界面使用 Geist 字体与石墨 / 中性灰双层色板；所有颜色、圆角、间距与状态样式来自同一套设计 token。
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">动效与可访问性</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">交互动效控制在 120–200ms，不使用回弹或弹性缓动。</p>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                    <div className="min-w-0 flex-1">
                      <div className="text-[12.5px] font-medium text-text">减少动态效果</div>
                      <p className="mt-0.5 max-w-[520px] text-[11.5px] leading-relaxed text-text-muted">
                        开启后会禁用界面中的过渡与动画；系统级的「减少动画」偏好始终会被自动尊重，无论此开关是否开启。
                      </p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={reduceMotion}
                      onClick={() => setReduceMotion(!reduceMotion)}
                      className={clsx(
                        'inline-flex h-7 items-center gap-2 rounded-[6px] border px-2 text-[11.5px] font-medium transition-colors',
                        reduceMotion ? 'border-[color-mix(in_srgb,var(--success)_28%,transparent)] bg-success-soft text-success' : 'border-border bg-bg text-text-muted',
                      )}
                    >
                      <span className={clsx('h-3.5 w-6 rounded-full p-0.5 transition-colors', reduceMotion ? 'bg-success/70' : 'bg-border-strong')}>
                        <span className={clsx('block h-2.5 w-2.5 rounded-full bg-bg-elev transition-transform', reduceMotion && 'translate-x-2.5')} />
                      </span>
                      {reduceMotion ? '已减少动效' : '跟随系统 / 标准动效'}
                    </button>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">语言</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">当前界面语言。</p>
                    </div>
                    <span className="badge bg-bg-elev2 text-text-faint">简体中文</span>
                  </div>
                  <div className="px-4 py-3.5">
                    {startup !== null && (
                      <label className="mb-3 block text-xs"><input type="checkbox" checked={startup}
                        onChange={(e) => void updateStartup(e.target.checked)} /> 登录 Windows 时启动 QuotaForge</label>
                    )}
                    {'Notification' in window && (
                      <label className="mb-3 block text-xs"><input type="checkbox" checked={notify}
                        onChange={async (e) => {
                          const on = e.target.checked
                          if (on && await Notification.requestPermission() !== 'granted') {
                            toast('info', '系统未授权通知', '请在系统或浏览器中允许通知。')
                            return
                          }
                          localStorage.setItem('qf.notify', on ? 'yes' : 'no')
                          setNotify(on)
                        }} /> 后台运行时接收额度提醒</label>
                    )}
                    <label className="label" htmlFor="settings-language">界面语言</label>
                    <select id="settings-language" className="select max-w-[280px]" value="zh" disabled aria-describedby="language-hint">
                      <option value="zh">简体中文</option>
                    </select>
                    <p id="language-hint" className="hint max-w-[600px]">
                      当前版本仅提供简体中文界面。
                    </p>
                  </div>
                </section>
              </div>
            )}

            {category === 'scheduling' && (
              <div className="space-y-4">
                {saveError && <ErrorState compact title="无法保存调度设置" message={saveError} />}
                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">调度并发</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">全局同时执行的任务上限；每个账号与角色的并发限制仍会单独生效。</p>
                    </div>
                  </div>
                  <div className="grid grid-cols-[1fr_160px] items-center gap-4 px-4 py-3.5">
                    <div>
                      <div className="text-[12.5px] font-medium text-text">最大并行任务数</div>
                      <p className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">调度器每一轮最多同时运行的任务数量。值越大，占用的账号并发与本地资源越多（1–8）。</p>
                    </div>
                    <input
                      className="input mono text-[12.5px]"
                      type="number"
                      min={1}
                      max={8}
                      step={1}
                      value={maxParallel}
                      onChange={(e) => setMaxParallel(e.target.value)}
                      aria-label="最大并行任务数"
                    />
                  </div>
                  <div className="grid grid-cols-[1fr_160px] items-center gap-4 border-t border-border px-4 py-3.5">
                    <div>
                      <div className="text-[12.5px] font-medium text-text">验证命令超时（秒）</div>
                      <p className="mt-0.5 text-[11.5px] leading-relaxed text-text-muted">单条测试或验证命令的最长运行时间，超时会被终止并视为验证失败（5–3600 秒）。</p>
                    </div>
                    <input
                      className="input mono text-[12.5px]"
                      type="number"
                      min={5}
                      max={3600}
                      step={1}
                      value={verifyTimeout}
                      onChange={(e) => setVerifyTimeout(e.target.value)}
                      aria-label="验证命令超时秒数"
                    />
                  </div>
                </section>

                <section
                  className={clsx(
                    'panel overflow-hidden',
                    !approvalRequired && 'border-[color-mix(in_srgb,var(--danger)_35%,transparent)]',
                  )}
                >
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">合并审批</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">决定通过测试与审计的任务是否必须由你本人批准后才合并。</p>
                    </div>
                    {approvalRequired ? (
                      <span className="badge badge-success"><ShieldCheck size={11} />人工审批开启</span>
                    ) : (
                      <span className="badge badge-danger"><TriangleAlert size={11} />自动合并</span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-start justify-between gap-4 px-4 py-3.5">
                    <div className="min-w-0 flex-1">
                      <div className="text-[12.5px] font-medium text-text">合并到基准分支前必须人工批准</div>
                      <p className="mt-0.5 max-w-[540px] text-[11.5px] leading-relaxed text-text-muted">
                        开启时，任务在等待审批阶段暂停，你必须查看差异与运行结果后点击「批准合并」；关闭后，通过验证与审计的任务会被引擎自动合并到基准分支，不再询问你。
                      </p>
                      {!approvalRequired && (
                        <div className="mt-2 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-danger-soft px-3 py-2 text-[11.5px] leading-relaxed text-danger">
                          关闭人工审批会跳过成果中心的最后一道人工闸门。任务仍会经过测试与审计，但会直接改写本地基准分支（不会推送远程）。请确认这是你想要的。
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={approvalRequired}
                      onClick={() => setApprovalRequired((v) => !v)}
                      className={clsx(
                        'inline-flex h-7 shrink-0 items-center gap-2 rounded-[6px] border px-2 text-[11.5px] font-medium transition-colors',
                        approvalRequired ? 'border-[color-mix(in_srgb,var(--success)_28%,transparent)] bg-success-soft text-success' : 'border-[color-mix(in_srgb,var(--danger)_35%,transparent)] bg-danger-soft text-danger',
                      )}
                    >
                      <span className={clsx('h-3.5 w-6 rounded-full p-0.5 transition-colors', approvalRequired ? 'bg-success/70' : 'bg-danger/70')}>
                        <span className={clsx('block h-2.5 w-2.5 rounded-full bg-bg-elev transition-transform', !approvalRequired && 'translate-x-2.5')} />
                      </span>
                      {approvalRequired ? '必须人工批准' : '自动合并'}
                    </button>
                  </div>
                </section>

                <div className="flex items-center justify-between gap-3">
                  <span className="text-[11.5px] text-text-faint">保存后会立即通知调度器重新评估队列。</span>
                  <button type="button" className="btn btn-primary" onClick={requestSaveScheduling} disabled={updateSettings.isPending}>
                    {updateSettings.isPending ? <InlineLoading label="保存中" /> : (<><Save size={13} />保存调度设置</>)}
                  </button>
                </div>
                <BudgetPanel />
              </div>
            )}

            {category === 'workspace' && (
              <div className="space-y-4">
                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">本地目录</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">由本地后端环境变量（QF_DATA_DIR / QF_WORKSPACE_DIR）决定，界面只读展示。</p>
                    </div>
                  </div>
                  <div className="px-4 py-3.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11.5px] text-text-muted">默认工作区目录</span>
                      <button type="button" className="btn btn-xs" onClick={() => void openFolder(staticInfo.workspace_dir)}>
                        <FolderOpen size={11} />
                        打开目录
                      </button>
                    </div>
                    <div className="mono mt-1.5 flex items-center gap-2 rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[11.5px] text-text">
                      <span className="min-w-0 flex-1 break-all">{staticInfo.workspace_dir}</span>
                      <CopyButton text={staticInfo.workspace_dir} iconOnly label="复制工作区目录" />
                    </div>
                    <div className="mt-3 text-[11.5px] text-text-muted">数据目录（数据库、密钥引用与模拟会话检查点）</div>
                    <div className="mono mt-1.5 flex items-center gap-2 rounded-[6px] border border-border bg-bg px-2.5 py-2 text-[11.5px] text-text">
                      <span className="min-w-0 flex-1 break-all">{staticInfo.data_dir}</span>
                      <CopyButton text={staticInfo.data_dir} iconOnly label="复制数据目录" />
                    </div>
                    <p className="hint">修改目录需要设置环境变量后重启应用；已登记项目的路径保存在本地数据库中，不会因工作区目录变化而自动移动。</p>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <h2 className="panel-title">运行参数</h2>
                    <span className="text-[11px] text-text-faint">只读</span>
                  </div>
                  <div className="py-1">
                    <ReadonlyRow label="本地后端监听地址" value={`${staticInfo.host}:${staticInfo.port}`} />
                    <ReadonlyRow label="后端默认并发" value={`${staticInfo.default_max_parallel} 个任务`} />
                    <ReadonlyRow label="验证命令默认超时" value={`${staticInfo.default_verify_timeout_seconds} 秒`} />
                    <ReadonlyRow label="命令白名单" value={staticInfo.command_allowlist.join('、') || '—'} />
                  </div>
                </section>

                <div className="rounded-[7px] border border-border bg-bg-elev px-4 py-2.5 text-[11.5px] leading-relaxed text-text-faint">
                  后端仅绑定 127.0.0.1 回环地址，不向局域网或公网暴露管理端口；桌面应用通过本机回环地址访问它，退出时会结束由它启动的后端进程。
                </div>
              </div>
            )}

            {category === 'diagnostics' && (
              <div className="space-y-4">
                {saveError && <ErrorState compact title="无法保存日志设置" message={saveError} />}
                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">日志级别</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">控制本地后端进程写入日志的详细程度，不改变事件流记录。</p>
                    </div>
                    <span className="badge bg-bg-elev2 text-text-muted">当前 {runtime.log_level}</span>
                  </div>
                  <div className="px-4 py-3.5">
                    <label className="label" htmlFor="settings-log-level">后端日志级别</label>
                    <select id="settings-log-level" className="select max-w-[280px]" value={logLevel} onChange={(e) => setLogLevel(e.target.value)}>
                      <option value="DEBUG">DEBUG · 最详细，排查问题</option>
                      <option value="INFO">INFO · 默认，记录关键流程</option>
                      <option value="WARNING">WARNING · 仅警告与错误</option>
                      <option value="ERROR">ERROR · 仅错误</option>
                    </select>
                    <p className="hint max-w-[600px]">DEBUG 会显著增加日志量，只在排查问题时短期使用。日志级别变更后立即写入本地设置并对之后的后端日志生效。</p>
                    <div className="mt-3">
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => {
                          setSaveError(null)
                          setConfirmLog(logLevel)
                        }}
                        disabled={updateSettings.isPending}
                      >
                        <Save size={13} />
                        保存日志级别
                      </button>
                    </div>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <h2 className="panel-title">当前运行状态</h2>
                    <span className="text-[11px] text-text-faint">只读诊断</span>
                  </div>
                  <div className="py-1">
                    <ReadonlyRow label="应用版本" value={`v${staticInfo.version}`} />
                    <ReadonlyRow label="后端地址" value={`${staticInfo.host}:${staticInfo.port}`} />
                    <ReadonlyRow label="实时事件流" value={wsStatus === 'online' ? '已连接' : wsStatus === 'connecting' ? '连接中' : '已断开，正在重连'} />
                    <ReadonlyRow label="凭据存储后端" value={staticInfo.secret_backend} />
                    <ReadonlyRow label="桌面容器" value={isDesktop ? 'Tauri / WebView 桌面窗口' : '浏览器预览（非最终交付形态）'} />
                  </div>
                </section>
              </div>
            )}

            {category === 'security' && (
              <div className="space-y-4">
                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <div>
                      <h2 className="panel-title">凭据与隐私</h2>
                      <p className="mt-0.5 text-[11.5px] text-text-muted">QuotaForge 本地优先，从不上传项目代码或账号凭据。</p>
                    </div>
                    <span className="badge badge-success"><ShieldCheck size={11} />本地存储</span>
                  </div>
                  <div className="space-y-2.5 px-4 py-3.5 text-[12px] leading-relaxed text-text-muted">
                    <p>· API Key 与登录凭据只写入 Windows 凭据管理器或本地加密库，存储后端当前为 <code className="inline-code">{staticInfo.secret_backend}</code>。接口只返回「是否已保存」标记，不向前端回传明文。</p>
                    <p>· 项目文件、任务描述、diff 与成果都保存在本机；不自动推送 Git 远程，也不自动合并未经你批准的任务。</p>
                    <p>· 后端只监听 <code className="inline-code">{staticInfo.host}:{staticInfo.port}</code> 回环地址，不对局域网或公网暴露管理端口。</p>
                    <p>· 模型、额度与用量中无法获取的数据会明确显示为未知或未实现，不会捏造平台返回值。</p>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <h2 className="panel-title">账号与授权入口</h2>
                  </div>
                  <div className="grid grid-cols-1 divide-y divide-border sm:grid-cols-2 sm:divide-x sm:divide-y-0">
                    <button type="button" className="row-hover flex items-start gap-2.5 px-4 py-3.5 text-left" onClick={() => navigate('/providers')}>
                      <Cable size={15} className="mt-0.5 shrink-0 text-text-faint" />
                      <span>
                        <span className="block text-[12.5px] font-medium text-text">平台与账号</span>
                        <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">添加、检查、更新凭据或断开账号连接；管理模型可用性。</span>
                      </span>
                    </button>
                    <button type="button" className="row-hover flex items-start gap-2.5 px-4 py-3.5 text-left" onClick={() => navigate('/team')}>
                      <ClipboardList size={15} className="mt-0.5 shrink-0 text-text-faint" />
                      <span>
                        <span className="block text-[12.5px] font-medium text-text">AI 团队与角色权限</span>
                        <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">为每个角色单独绑定平台、账号、模型与操作权限，查看版本历史。</span>
                      </span>
                    </button>
                  </div>
                </section>
                <LegacyAuthorizationPanel />
              </div>
            )}

            {category === 'about' && (
              <div className="space-y-4">
                <section className="panel overflow-hidden">
                  <div className="flex items-start gap-4 px-5 py-5">
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[10px] border border-border bg-bg-elev2">
                      <svg width="32" height="32" viewBox="0 0 512 512" aria-hidden="true">
                        <rect width="512" height="512" rx="110" fill="#171a24" />
                        <path d="M286.3 365.9 A124 124 0 1 1 365.9 286.3" fill="none" stroke="#e9ebf5" strokeWidth="46" strokeLinecap="round" />
                        <path d="M339 339 L398 398" stroke="#8c93e8" strokeWidth="46" strokeLinecap="round" />
                      </svg>
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-text">QuotaForge</h2>
                        <span className="badge bg-bg-elev2 text-text-muted">v{staticInfo.version}</span>
                        <span className="badge badge-accent">桌面端前端</span>
                      </div>
                      <p className="mt-1.5 text-[12.5px] leading-relaxed text-text-muted">
                        本地优先的多平台、多模型、多账号 AI 团队协作与任务调度程序。把技术规划、美术设计、代码实现、测试与审计交给不同智能体，同时把合并批准权保留在你自己手里。
                      </p>
                      <div className="mt-2.5 flex flex-wrap gap-1.5 text-[11px] text-text-faint">
                        <span className="badge bg-bg-elev2">React + TypeScript + Vite</span>
                        <span className="badge bg-bg-elev2">FastAPI 本地后端</span>
                        <span className="badge bg-bg-elev2">Tauri 2 桌面容器</span>
                        <span className="badge bg-bg-elev2">Windows 原生 WebView2</span>
                      </div>
                    </div>
                  </div>
                </section>

                {isDesktop && (
                  <section className="panel overflow-hidden">
                    <div className="panel-head">
                      <div>
                        <h2 className="panel-title">关闭窗口行为</h2>
                        <p className="mt-0.5 text-[11.5px] text-text-muted">
                          默认保持原有行为：关闭窗口即退出。仅在你明确选择后才会最小化到系统托盘。
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2 px-4 py-3.5">
                      {(
                        [
                          ['exit', '关闭窗口时退出', '停止接收新任务并安全退出应用。'],
                          ['tray', '最小化到系统托盘', '隐藏窗口但后台与授权时钟继续运行；可在托盘恢复、查看任务或显式退出。'],
                        ] as const
                      ).map(([key, label, hint]) => (
                        <button
                          key={key}
                          type="button"
                          disabled={closeSaving}
                          onClick={() => void changeCloseBehavior(key)}
                          className={clsx(
                            'flex-1 rounded-[6px] border px-3 py-2.5 text-left transition-colors disabled:opacity-60',
                            closeBehavior === key
                              ? 'border-accent bg-accent-soft'
                              : 'border-border bg-bg hover:border-border-strong',
                          )}
                        >
                          <span className="block text-[12.5px] font-medium text-text">{label}</span>
                          <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">{hint}</span>
                        </button>
                      ))}
                    </div>
                    {closeBehavior === 'tray' && (
                      <p className="border-t border-border px-4 py-2.5 text-[11.5px] leading-relaxed text-text-muted">
                        托盘不可用或创建失败时不会隐藏窗口；运行中的任务在退出前会等待完成或安全停止，未确认停止时会明确提示，不会显示为已退出。
                      </p>
                    )}
                  </section>
                )}

                <Updates version={staticInfo.version} />

                <section className="panel overflow-hidden">
                  <div className="panel-head">
                    <h2 className="panel-title">运行信息</h2>
                  </div>
                  <div className="py-1">
                    <ReadonlyRow label="桌面容器" value={isDesktop ? 'Tauri 2（WebView2 原生窗口）' : '浏览器预览（开发模式）'} />
                    <ReadonlyRow label="后端版本" value={`v${staticInfo.version}`} />
                    <ReadonlyRow label="本地数据目录" value={middleTruncate(staticInfo.data_dir, 52)} />
                    <ReadonlyRow label="默认工作区" value={middleTruncate(staticInfo.workspace_dir, 52)} />
                  </div>
                </section>

                <div className="flex items-start gap-2 rounded-[7px] border border-border bg-bg-elev px-4 py-2.5 text-[11.5px] leading-relaxed text-text-faint">
                  <Activity size={13} className="mt-0.5 shrink-0" />
                  <span>当前构建不包含遥测、崩溃上报云端或广告组件。所有任务事件、用量与日志均保存在本地。</span>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirmAutoMerge}
        title="关闭人工合并审批？"
        description="关闭后，通过测试与审计的任务会被自动合并到其项目的基准分支，不再等待你批准。虽然不会推送到远程，但这会直接改动本地分支内容。"
        details={
          <div className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2.5 text-[12px] leading-relaxed text-danger">
            建议保持人工审批开启：你可以在任务待审批时查看 diff、测试报告与审计结论，再决定批准合并或驳回返工。
          </div>
        }
        confirmLabel="关闭人工审批并保存"
        tone="danger"
        loading={updateSettings.isPending}
        onCancel={() => setConfirmAutoMerge(false)}
        onConfirm={() => {
          setConfirmAutoMerge(false)
          void patchScheduling({
            max_parallel: Number(maxParallel),
            require_merge_approval: false,
            verify_timeout_seconds: Number(verifyTimeout),
          })
        }}
      />

      <ConfirmDialog
        open={!!confirmLog}
        title={confirmLog === 'DEBUG' ? '启用 DEBUG 日志级别？' : '保存日志级别？'}
        description={
          confirmLog === 'DEBUG'
            ? 'DEBUG 会记录非常详细的后端运行信息，日志量会明显增加，仅建议在排查问题时短期开启。'
            : `日志级别将保存为 ${confirmLog}，立即对之后的本地后端日志生效。`
        }
        confirmLabel="保存日志级别"
        tone={confirmLog === 'DEBUG' ? 'danger' : 'primary'}
        loading={updateSettings.isPending}
        onCancel={() => setConfirmLog(null)}
        onConfirm={() => {
          const value = confirmLog
          setConfirmLog(null)
          if (value) void patchScheduling({ log_level: value })
        }}
      />
    </div>
  )
}
