import { useState } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { isDesktopSession } from '../../lib/desktopSession'

type Project = { id: number; name: string; path: string; available?: boolean }
type EligibleProject = Project & { testAvailable: boolean }
type Account = { id: number; label: string; provider: string; execution: boolean; available?: boolean }
type Budget = { unit: string; window: string; cap: number; label: string; project?: number; previousCap?: number | null; revision?: number }
type Initialization = { id: string; repo: string; ref: string; branch: string; targetPath: string; name: string; team: number | null; teamName: string }
type Maintenance = { id: string; project: number | string; branch: string; head: string; paths: string[]; reason: string; fixedTests: false; manualMerge: true }
type Proposal = {
  projects: Project[]
  accounts: Account[]
  tests: { id: number; name: string; path: string }[]
  minutes: number
  taskLimit: number
  operations: { id: string; label: string }[]
  budget: Budget[]
  initializations?: Initialization[]
  maintenance?: Maintenance[]
}
type Pending = { id: string; fingerprint: string; trusted: boolean; expires: number; preview: string; proposal?: Proposal; stale?: boolean }
type Grant = { id: string; end: number; remaining: number; projects: Project[]; accounts: Account[]; tests: number[]; operations?: Proposal['operations']; budget?: Proposal['budget']; initializations?: Proposal['initializations']; maintenance?: Proposal['maintenance'] }
type Inventory = { projects: EligibleProject[]; accounts: Account[] }
export type RoutineStatus = {
  target: string
  device: { fingerprint: string } | null
  pending: Pending | null
  grant: Grant | null
  inventory: Inventory
}
type Decision = { action: 'allow' | 'deny'; pending: string; fingerprint: string; preview: string }
type Action = Decision | { action: 'status' | 'revoke' | 'forget' }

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
const accountMode = (a: Account) => a.execution ? '官方订阅 · 可执行' : '仅管理与绑定 · 不执行'

// Treat incomplete/older proposals as non-actionable rather than reconstructing
// an authorization from mutable inventory or UI defaults.
function completeProposal(p: Proposal | undefined): p is Proposal {
  const str = (s: unknown): s is string => typeof s === 'string' && s.trim().length > 0
  const id = (v: unknown) => typeof v === 'number' && Number.isInteger(v) && v > 0
  const array = <T,>(value: T[] | undefined, check: (v: T) => boolean) => Array.isArray(value) && value.every(v=>v != null && check(v))
  return !!p && Number.isInteger(p.minutes) && p.minutes >= 0 && p.minutes <= 44640
    && Number.isInteger(p.taskLimit) && p.taskLimit >= 0 && p.taskLimit <= 100
    && array(p.projects, v=>id(v.id) && str(v.name) && str(v.path))
    && array(p.accounts, v=>id(v.id) && str(v.label) && str(v.provider) && typeof v.execution === 'boolean')
    && array(p.tests, v=>id(v.id) && str(v.name) && str(v.path))
    && array(p.operations, v=>str(v.id) && str(v.label))
    && array(p.budget, v=>str(v.unit) && str(v.window) && str(v.label) && Number.isFinite(v.cap) && v.cap >= 0
      && (v.project===undefined || id(v.project))
      && (v.previousCap===undefined || v.previousCap===null || Number.isFinite(v.previousCap) && v.previousCap>=0)
      && (v.revision===undefined || Number.isInteger(v.revision) && v.revision>=0))
    && (p.initializations === undefined || array(p.initializations, v=>str(v.id) && str(v.repo) && str(v.ref) && str(v.branch) && str(v.targetPath) && str(v.name) && (v.team===null || id(v.team)) && str(v.teamName)))
    && (p.maintenance === undefined || array(p.maintenance, v=>str(v.id) && (id(v.project)||str(v.project)) && str(v.branch) && str(v.head) && str(v.reason) && array(v.paths, str) && v.fixedTests===false && v.manualMerge===true))
}


function InitializationDetails({ item }: {item: Initialization}) {
  return <li className="break-all rounded border border-border p-2">
    <p>项目名称：{item.name}</p>
    <p>仓库：{item.repo}</p>
    <p>来源 Git 引用：{item.ref}</p>
    <p>新建本地候选分支：{item.branch}</p>
    <p>目标：{item.targetPath}</p>
    <p>团队：{item.teamName}{item.team===null?'（不自动绑定）':'（编号 '+item.team+'）'}</p>
    <p className="text-xs text-text-muted">初始化申请编号：{item.id}</p>
  </li>
}

function MaintenanceDetails({ item, projects }: {item: Maintenance; projects: Project[]}) {
  const project = projects.find(p=>p.id===item.project)
  return <li className="rounded border border-border p-2">
    <p className="break-all">项目：{project?project.name+'（编号 '+project.id+'）':item.project}</p>
    <p className="break-all">候选分支：{item.branch}</p>
    <p className="break-all">锁定提交：{item.head}</p>
    <p className="break-words">原因：{item.reason}</p>
    <ul className="list-disc pl-4">{item.paths.map(path=><li key={path} className="break-all">{path}</li>)}</ul>
    <p className="text-warn">此维护不允许执行指定测试，成果必须人工审查并合并。</p>
    <p className="break-all text-xs text-text-muted">维护申请编号：{item.id}</p>
  </li>
}

function BudgetDetails({ item }: {item: Budget}) {
  const unit = ({tokens:'令牌（tokens）',credits:'积分（credits）',usd:'美元（USD）'} as Record<string,string>)[item.unit] ?? item.unit
  const window = ({total:'累计',day:'每日',month:'每月'} as Record<string,string>)[item.window] ?? item.window
  return <li className="break-words">
    <p>{item.label}：新上限 {item.cap} {unit} / {window}</p>
    {item.previousCap!==undefined && <p>原上限：{item.previousCap===null?'未设置有限上限':item.previousCap+' '+unit+' / '+window}</p>}
    {item.project!==undefined && <p>预算项目编号：{item.project}</p>}
    {item.revision!==undefined && <p>原策略版本：{item.revision}</p>}
    <p className="text-warn">项目预算策略持续生效，不会随着本次授权到期或撤销而恢复原值。</p>
  </li>
}

function ScopeRequest({ pending, disabled, approvalFailed, submit, replacing }: {
  pending: Pending; disabled: boolean; approvalFailed: boolean; submit: (action: Decision) => Promise<void>; replacing: boolean
}) {
  // Freeze exactly the signed preview and proposal which the owner actually saw.
  // An inventory refresh never supplies or edits any proposed permission.
  const [original] = useState(() => ({
    preview: pending.preview,
    proposal: pending.proposal,
    encoded: JSON.stringify(pending.proposal),
  }))
  const [verified, setVerified] = useState(false)
  const expired = Date.now() >= pending.expires * 1000
  const changed = original.preview !== pending.preview || original.encoded !== JSON.stringify(pending.proposal)
  const valid = completeProposal(original.proposal) && typeof original.preview === 'string' && original.preview.length > 0
  // Refusing the exact pending request must remain available even when its
  // scope is stale or incomplete. Only approval depends on scope validity.
  const mayDeny = !disabled && !changed && typeof original.preview === 'string' && original.preview.length > 0
  const mayAllow = mayDeny && !expired && !pending.stale && !approvalFailed && valid && (pending.trusted || verified)
  const proposal = original.proposal
  function decide(action: Decision['action']) {
    if (action==='allow' ? (!mayAllow || Date.now() >= pending.expires * 1000) : !mayDeny) return
    void submit({action,pending:pending.id,fingerprint:pending.fingerprint,preview:original.preview})
  }
  return <section aria-label="待处理的授权申请" className="space-y-3 rounded-lg border border-border p-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-base font-semibold">{pending.trusted ? '奶龙已申请授权' : '新设备申请配对'}</h3>
      <span className="text-xs text-text-muted">申请有效至 {formatTime(pending.expires)}</span>
    </div>
    {pending.trusted
      ? <p>设备身份已验证。奶龙已准备好本次完整申请，你只需核对并允许或拒绝，无需逐项设置。</p>
      : <div className="space-y-2">
        <p className="font-medium">首次配对：请核对可信签名端显示的完整公钥指纹。</p>
        <code className="block select-text break-all rounded border border-border p-2">{pending.fingerprint}</code>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={verified} onChange={e => setVerified(e.target.checked)} /> 我已核对完整指纹，确认是我的奶龙设备。</label>
      </div>}
    {replacing && <p>允许本次申请将替换当前日常授权范围；拒绝不会扩大现有权限。</p>}
    <p className="text-xs text-text-muted">确认新授权会取代旧版单项目授权并结束旧版 Dot 临时授权；设备身份仍可继续使用。</p>
    {valid && proposal && <div className="space-y-3 rounded border border-border p-3">
      <h4 className="font-semibold">本次申请的完整权限</h4>
      <div>
        <h5 className="font-medium">项目根（{proposal.projects.length}）</h5>
        {proposal.projects.length===0?<p className="text-text-muted">未申请项目根</p>:<ul className="space-y-1">{proposal.projects.map(p=><li key={p.id} className="break-all rounded bg-bg-elev p-2"><p>{p.name}</p><p className="text-xs text-text-muted">{p.path}</p></li>)}</ul>}
      </div>
      <div>
        <h5 className="font-medium">账号组（{proposal.accounts.length}）</h5>
        {proposal.accounts.length===0?<p className="text-text-muted">未申请账号</p>:<ul className="space-y-1">{proposal.accounts.map(a=><li key={a.id} className="break-all rounded bg-bg-elev p-2">{a.label} · {a.provider}<span className="block text-xs text-text-muted">{accountMode(a)}</span></li>)}</ul>}
      </div>
      <div>
        <h5 className="font-medium">操作范围</h5>
        {proposal.operations.length===0?<p className="text-text-muted">未申请操作权限</p>:<ul className="list-disc space-y-1 pl-5">{proposal.operations.map(o=><li key={o.id} className="break-words">{o.label}</li>)}</ul>}
      </div>
      <div>
        <h5 className="font-medium">指定项目测试（{proposal.tests.length}）</h5>
        {proposal.tests.length===0?<p className="text-text-muted">未申请主机执行测试</p>:<>
          <p className="mb-1 text-warn">以下指定脚本以本机用户权限运行，不是系统沙箱。允许本次申请也意味着允许执行这些脚本及其调用的代码，请先核对。</p>
          <ul className="space-y-1">{proposal.tests.map(t=><li key={t.id+'|'+t.path} className="break-all rounded border border-border p-2">{t.name}<span className="block text-xs text-text-muted">{t.path}</span></li>)}</ul>
        </>}
      </div>
      {!!proposal.initializations?.length && <div>
        <h5 className="font-medium text-warn">初始化项目（创建本地工作区）</h5>
        <ul className="space-y-1">{proposal.initializations.map(i=><InitializationDetails key={i.id} item={i}/>)}</ul>
      </div>}
      {!!proposal.maintenance?.length && <div>
        <h5 className="font-medium text-warn">特殊维护范围</h5>
        <ul className="space-y-1">{proposal.maintenance.map(m=><MaintenanceDetails key={m.id} item={m} projects={proposal.projects}/>)}</ul>
      </div>}
      <div>
        <h5 className="font-medium">时长与用量上限</h5>
        <p>期限：{proposal.minutes===0?'持续至撤销（跨重启）':proposal.minutes+' 分钟'}</p>
        <p>开发任务与显式重审共享上限：{proposal.taskLimit} 次</p>
        {proposal.budget.length===0?<p className="text-text-muted">未申请新的预算策略，现有 QF 预算仍生效</p>:<ul className="list-disc space-y-1 pl-5">{proposal.budget.map((b,k)=><BudgetDetails key={k} item={b}/>)}</ul>}
        <p className="text-xs text-text-muted">一个开发任务最多预留三次订阅调用（开发、安全审查、代码审查），一次显式重审预留一次。此次数不是供应商实际费用上限，执行仍受账号、额度与预算校验限制。</p>
      </div>
      <p className="text-xs text-text-muted">仅本次列出的范围获授权。执行仍受文件安全、隔离工作区、测试审查、平台额度和独立验收约束。账号密钥、任意命令、项目根外访问、付费 API 执行、合并及发布不因日常授权而开放。</p>
    </div>}
    {!valid && <p role="alert">申请缺少完整权限清单或格式不兼容。请让奶龙重新发起签名申请；系统不会自动填补范围。</p>}
    {expired && <p role="alert">本次申请已过期，请让奶龙重新发起。</p>}
    {(changed || pending.stale) && <p role="alert">授权范围已变化，请让奶龙重新签名申请；本次不会自动扩大范围。</p>}
    {approvalFailed && <p className="text-warn">本次确认未成功，请让奶龙重新发起签名申请，或拒绝此申请。</p>}
    <div className="flex flex-wrap justify-end gap-2">
      <button type="button" className="btn" disabled={!mayDeny} onClick={()=>decide('deny')}>拒绝</button>
      <button type="button" className="btn btn-primary" disabled={!mayAllow} onClick={()=>decide('allow')}>允许</button>
    </div>
  </section>
}

export function CeoRoutinePanel({ status }: { status: UseQueryResult<RoutineStatus, Error> }) {
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [failedApproval,setFailedApproval] = useState('')
  const s = status.data

  async function submit(action: Decision | {action:'revoke'|'forget'}) {
    if (busy) return
    setBusy(true); setError('');setNotice('')
    try {
      await request(action)
      await status.refetch()
      setNotice(action.action==='allow'?'已确认授权':action.action==='deny'?'已拒绝本次申请':action.action==='revoke'?'授权已撤销':'设备信任与授权已撤销')
    } catch(e) {
      if(action.action==='allow') setFailedApproval(action.pending+'|'+action.preview)
      setError(e instanceof Error?e.message:'授权操作失败，请重试')
      void status.refetch()
    }
    finally {setBusy(false)}
  }
  return <section aria-label="奶龙日常授权" className="mt-3 space-y-3">
    {status.isError && <p role="alert">日常授权状态获取失败。请检查桌面连接；恢复前不接受新申请。<button type="button" className="btn ml-2" onClick={()=>void status.refetch()}>刷新状态</button></p>}
    {!s && !status.isError && <p>正在查看授权状态…</p>}
    {s && <>
      {s.grant ? <div className="rounded border border-border p-3 space-y-2">
        <p className="font-medium">{status.isError?'上次读取的授权状态（待确认）':'日常管理已授权'}</p>
        <p>{s.grant.end ? formatTime(s.grant.end)+' 到期' : '持续至撤销'} · 剩余 {s.grant.remaining} 次开发任务或重审</p>
        <details><summary>项目根及账号范围</summary>
          <ul className="my-2 space-y-1">{s.grant.projects.map(p=><li key={p.id} className="break-all">{p.name} · {p.path}{p.available===false?' · 已不可用':''}{s.grant?.tests.includes(p.id)?' · 已允许项目指定测试':''}</li>)}</ul>
          <ul className="space-y-1">{s.grant.accounts.map(a=><li key={a.id} className="break-all">{a.label} · {a.provider} · {accountMode(a)}{a.available===false?' · 已不可用':''}</li>)}</ul>
        </details>
        {s.grant.operations!==undefined && <div><p className="font-medium">已授权的操作</p>
          {s.grant.operations.length?<ul className="list-disc pl-5">{s.grant.operations.map(o=><li key={o.id}>{o.label}</li>)}</ul>:<p>未授权操作</p>}</div>}
        {s.grant.budget!==undefined && <div><p className="font-medium">预算策略</p>
          {s.grant.budget.length?<ul className="list-disc pl-5">{s.grant.budget.map((b,k)=><BudgetDetails key={k} item={b}/>)}</ul>:<p>没有新增预算策略，现有 QF 预算仍生效。</p>}</div>}
        {!!s.grant.initializations?.length && <div><p className="font-medium">已授权初始化</p>
          <ul className="space-y-1">{s.grant.initializations.map(i=><InitializationDetails key={i.id} item={i}/>)}</ul></div>}
        {!!s.grant.maintenance?.length && <div><p className="font-medium">已授权特殊维护</p>
          <ul className="space-y-1">{s.grant.maintenance.map(m=><MaintenanceDetails key={m.id} item={m} projects={s.grant!.projects}/>)}</ul></div>}
        <button type="button" className="btn" disabled={busy} onClick={()=>void submit({action:'revoke'})}>立即撤销日常授权</button>
      </div> : <p>{s.device ? '已信任设备，当前未授权日常管理。奶龙再次申请时，可直接点击允许。' : '尚未配对可信设备。请让奶龙从本机接口发起签名申请。'}</p>}
      {s.pending && <ScopeRequest key={s.pending.id+'|'+s.pending.fingerprint} pending={s.pending}
        disabled={busy || status.isError} approvalFailed={failedApproval===s.pending.id+'|'+s.pending.preview} replacing={!!s.grant} submit={submit}/>}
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
