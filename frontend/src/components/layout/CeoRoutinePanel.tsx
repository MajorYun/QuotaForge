import { useState } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { isDesktopSession } from '../../lib/desktopSession'

type Project = { id: number; name: string; path: string; available?: boolean }
type EligibleProject = Project & { testAvailable: boolean }
type Account = { id: number; label: string; provider: string; execution: boolean; available?: boolean }
type Pending = { id: string; fingerprint: string; trusted: boolean; expires: number; preview: string }
type Grant = { id: string; end: number; remaining: number; projects: Project[]; accounts: Account[]; tests: number[] }
type Inventory = { projects: EligibleProject[]; accounts: Account[] }
export type RoutineStatus = {
  target: string
  device: { fingerprint: string } | null
  pending: Pending | null
  grant: Grant | null
  inventory: Inventory
}
type Allow = {
  action: 'allow'; pending: string; fingerprint: string; preview: string; projects: number[]; accounts: number[]
  tests: number[]; minutes: number; taskLimit: number
}
type Action = Allow | { action: 'status' | 'revoke' | 'forget' }

async function request(action: Action): Promise<RoutineStatus> {
  const response = await fetch('/api/desktop/ceo-v3', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(action),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.error === 'string' ? data.error : '授权操作失败，请刷新状态后重试')
  return data
}

export function useRoutineStatus() {
  return useQuery({
    queryKey: ['ceo-routine-v3'], queryFn: () => request({ action: 'status' }),
    enabled: isDesktopSession, refetchInterval: 3000, retry: false,
  })
}

const formatTime = (seconds: number) => new Date(seconds * 1000).toLocaleString()
const toggle = (ids: number[], id: number) => ids.includes(id) ? ids.filter(x => x !== id) : [...ids, id]
const accountMode = (a: Account) => a.execution ? '官方订阅 · 可执行' : '仅管理与绑定 · 不执行'

function ScopeRequest({ pending, inventory, disabled, submit, replacing }: {
  pending: Pending; inventory: Inventory; disabled: boolean; submit: (action: Allow) => Promise<void>
  replacing: boolean
}) {
  // Freeze the offered IDs upon first display. Later inventory polling never
  // silently adds another account/root to an owner's pending decision.
  const [projects, setProjects] = useState(() => inventory.projects.map(p => p.id))
  const [accounts, setAccounts] = useState(() => inventory.accounts.map(a => a.id))
  const [tests, setTests] = useState<number[]>([])
  const [minutes, setMinutes] = useState(0)
  const [limit, setLimit] = useState(6)
  const [verified, setVerified] = useState(false)
  const [preview] = useState(pending.preview)
  const [offered] = useState(() => ({
    projects: new Map(inventory.projects.map(p => [p.id, p.path])),
    accounts: new Map(inventory.accounts.map(a => [a.id, a.provider])),
  }))
  const selectedProjects = inventory.projects.filter(p => projects.includes(p.id) && offered.projects.get(p.id) === p.path)
  const selectedAccounts = inventory.accounts.filter(a => accounts.includes(a.id) && offered.accounts.get(a.id) === a.provider)
  const selectedTests = tests.filter(id => selectedProjects.some(p => p.id === id && p.testAvailable))
  const expired = Date.now() >= pending.expires * 1000
  const scopeChanged = preview !== pending.preview || selectedProjects.length !== projects.length || selectedAccounts.length !== accounts.length
    || selectedTests.length !== tests.length
  const valid = Number.isInteger(minutes) && minutes >= 0 && minutes <= 44640 &&
    Number.isInteger(limit) && limit >= 1 && limit <= 100
  const maySubmit = !disabled && !expired && !scopeChanged && valid && (pending.trusted || verified)
  return <section aria-label="待处理的授权申请" className="space-y-3 rounded-lg border border-border p-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-base font-semibold">{pending.trusted ? '奶龙已申请日常管理授权' : '新设备申请配对'}</h3>
      <span className="text-xs text-text-muted">申请有效至 {formatTime(pending.expires)}</span>
    </div>
    {pending.trusted
      ? <p>设备身份已验证。你只需核对以下范围并点击允许，不需要复制验证码或逐个授权模型。</p>
      : <div className="space-y-2">
        <p className="font-medium">首次配对：请核对可信签名端显示的完整公钥指纹。</p>
        <code className="block select-text break-all rounded border border-border p-2">{pending.fingerprint}</code>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={verified} onChange={e => setVerified(e.target.checked)} /> 我已与可信签名端核对完整指纹，确认是我的奶龙设备。</label>
      </div>}
    {replacing && <p>本次确认将替换当前日常授权范围。</p>}
    <p className="text-xs text-text-muted">确认新授权会取代旧版单项目授权并结束旧版 Dot 临时授权；设备身份仍可继续使用。</p>
    <div className="rounded border border-border p-3 space-y-2">
      <p className="font-medium">授权范围 · {selectedProjects.length} 个项目根、{selectedAccounts.length} 个账号组</p>
      <p className="break-all text-xs">项目：{selectedProjects.slice(0,8).map(p=>p.name).join('、')||'无'}{selectedProjects.length>8?'（其余见详情）':''}</p>
      <p className="break-all text-xs">账号：{selectedAccounts.slice(0,8).map(a=>a.label).join('、')||'无'}{selectedAccounts.length>8?'（其余见详情）':''}</p>
      <p>日常管理包括项目、团队、角色与模型绑定、任务安排和停止、查看进展与成果。每项隔离开发任务最多选择 8 个普通文本文件（单文件上限 32 KiB），已有和新增文件无需逐个确认。</p>
      <p className="text-text-muted">仅允许选定项目根内的受限操作。禁止读取密钥、访问项目根外文件、任意命令或联网工具；第三方安装、付费 API 执行、合并和发布需另行审批。现阶段仅支持受限开发和指定测试。</p>
      <details>
        <summary className="cursor-pointer font-medium">查看或调整项目根及账号组</summary>
        <div className="mt-2 space-y-3">
          <h4 className="font-medium">已导入且可授权的项目根</h4>
          {!inventory.projects.length && <p>当前没有可授权项目根；如需开发，请先导入项目。</p>}
          {inventory.projects.map(p => {
            const offeredRoot = offered.projects.get(p.id) === p.path
            return <div key={p.id} className="space-y-1 rounded border border-border p-2">
              <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={projects.includes(p.id)} disabled={!offeredRoot || disabled} onChange={() => {setProjects(toggle(projects,p.id));setTests(old=>old.filter(id=>id!==p.id))}}/><span className="min-w-0">{p.name}{!offeredRoot && '（范围已变化，请重新申请）'}<span className="block break-all text-xs text-text-muted">{p.path}</span></span></label>
              {p.testAvailable && projects.includes(p.id) && offeredRoot &&
                <label className="flex items-start gap-2 pl-5 text-xs"><input type="checkbox" className="mt-1" checked={tests.includes(p.id)} disabled={disabled} onChange={()=>setTests(toggle(tests,p.id))}/> 允许执行该项目已审查并提交的 tests/qf_verify.py（以本机用户权限运行，不是系统沙箱；请先核对脚本及其调用的代码）</label>}
            </div>
          })}
          <h4 className="font-medium">账号组（组内可用模型由奶龙选择）</h4>
          {!inventory.accounts.length && <p>当前没有可授权账号；如需绑定模型，请先配置账号。</p>}
          {inventory.accounts.map(a => <label key={a.id} className="flex items-start gap-2 rounded border border-border p-2">
            <input type="checkbox" className="mt-1" checked={accounts.includes(a.id)} disabled={offered.accounts.get(a.id)!==a.provider || disabled} onChange={()=>setAccounts(toggle(accounts,a.id))}/>
            <span className="min-w-0 break-all">{a.label} · {a.provider}<span className="block text-xs text-text-muted">{accountMode(a)}</span></span>
          </label>)}
          <label className="flex flex-wrap items-center gap-2">授权时长
            <select aria-label="日常授权时长" className="btn" value={minutes} onChange={e=>setMinutes(Number(e.target.value))} disabled={disabled}>
              {[0,15,60,1440,10080,43200,44640].map((n,i)=><option key={n} value={n}>{['持续至撤销','15 分钟','1 小时','1 天','1 周','30 天','31 天'][i]}</option>)}
            </select>
          </label>
          <label className="flex flex-wrap items-center gap-2">开发任务上限
            <input aria-label="开发任务上限" type="number" className="input w-24" min={1} max={100} step={1} value={limit} onChange={e=>setLimit(Number(e.target.value))} disabled={disabled}/>
          </label>
        </div>
      </details>
      <p>期限：{minutes===0?'持续至撤销（跨重启）':minutes+' 分钟'} · 最多 {limit} 个开发任务（含返工，每项可能使用三次订阅调用）</p>
      <p className="text-xs text-text-muted">任务次数限制不是实际消费金额上限。指定测试默认未授权，可依项目选择。</p>
    </div>
    {expired && <p role="alert">本次申请已过期，请让奶龙重新发起。</p>}
    {scopeChanged && <p role="alert">授权范围已变化，请让奶龙重新发起；本次不会自动扩大范围。</p>}
    <button type="button" className="btn btn-primary w-full" disabled={!maySubmit}
      onClick={()=>void submit({action:'allow',pending:pending.id,fingerprint:pending.fingerprint,preview,
        projects:selectedProjects.map(p=>p.id),accounts:selectedAccounts.map(a=>a.id),tests:selectedTests,minutes,taskLimit:limit})}>
      允许日常管理与受限开发
    </button>
  </section>
}

export function CeoRoutinePanel({ status }: { status: UseQueryResult<RoutineStatus, Error> }) {
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const s = status.data

  async function submit(action: Allow | {action:'revoke'|'forget'}) {
    if (busy) return
    setBusy(true); setError('');setNotice('')
    try {
      await request(action)
      await status.refetch()
      setNotice(action.action==='allow'?'已确认授权':action.action==='revoke'?'授权已撤销':'设备信任与授权已撤销')
    } catch(e) { setError(e instanceof Error?e.message:'授权操作失败，请重试') }
    finally {setBusy(false)}
  }
  return <section aria-label="奶龙日常授权" className="mt-3 space-y-3">
    {status.isError && <p role="alert">日常授权状态获取失败。请检查桌面连接；恢复前不接受新申请。<button type="button" className="btn ml-2" onClick={()=>void status.refetch()}>刷新状态</button></p>}
    {!s && !status.isError && <p>正在查看授权状态…</p>}
    {s && <>
      {s.grant ? <div className="rounded border border-border p-3 space-y-2">
        <p className="font-medium">{status.isError?'上次读取的授权状态（待确认）':'日常管理已授权'}</p>
        <p>{s.grant.end ? formatTime(s.grant.end)+' 到期' : '持续至撤销'} · 剩余 {s.grant.remaining} 个开发任务</p>
        <details><summary>项目根及账号范围</summary>
          <ul className="my-2 space-y-1">{s.grant.projects.map(p=><li key={p.id} className="break-all">{p.name} · {p.path}{p.available===false?' · 已不可用':''}{s.grant?.tests.includes(p.id)?' · 已允许项目指定测试':''}</li>)}</ul>
          <ul className="space-y-1">{s.grant.accounts.map(a=><li key={a.id} className="break-all">{a.label} · {a.provider} · {accountMode(a)}{a.available===false?' · 已不可用':''}</li>)}</ul>
        </details>
        <button type="button" className="btn" disabled={busy} onClick={()=>void submit({action:'revoke'})}>立即撤销日常授权</button>
      </div> : <p>{s.device ? '已信任设备，当前未授权日常管理。奶龙再次申请时，可直接点击允许。' : '尚未配对可信设备。请让奶龙从本机接口发起签名申请。'}</p>}
      {s.pending && <ScopeRequest key={s.pending.id+'|'+s.pending.fingerprint} pending={s.pending} inventory={s.inventory}
        disabled={busy || status.isError} replacing={!!s.grant} submit={submit}/>}
      {!s.pending && <p className="text-text-muted">等待奶龙发起授权申请。新申请会在“奶龙授权”按钮提示，无需重复打开窗口检查。</p>}
      {s.device && <details><summary>已信任设备 · 管理与诊断</summary>
        <p className="my-2 break-all select-text">公钥指纹：{s.device.fingerprint}</p>
        <p>信任设备与日常授权独立。撤销授权不会删除设备身份；取消设备信任会同时撤销授权。</p>
        <button type="button" className="btn mt-2" disabled={busy} onClick={()=>{if(window.confirm('取消设备信任，并立即撤销日常授权？下次需要重新核对配对指纹。'))void submit({action:'forget'})}}>取消设备信任</button>
      </details>}
    </>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </section>
}
