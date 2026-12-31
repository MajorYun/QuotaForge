import { useState, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import { isDesktopSession } from '../../lib/desktopSession'

type State = { scheduled:boolean; start:string; end:string; execute:boolean; tasks:number; requests:number; active: boolean; projects: number[]; accounts: number[]; seconds: number; mode: string }
async function manage(action: string, data = {}): Promise<State> {
  const response = await fetch('/api/desktop/dot', {
    method: 'POST', headers: { 'Content-Type':'application/json' }, body: JSON.stringify({ action, ...data }),
  })
  if (!response.ok) throw new Error('请核对项目、团队和系统凭据管理器')
  return response.json()
}

export function DotPanel() {
  const dialog = useRef<HTMLDialogElement>(null)
  const [opened, setOpened] = useState(false)
  const [selected, setSelected] = useState<number[]>([])
  const [accounts, setAccounts] = useState<number[]>([])
  const [mode, setMode] = useState('read')
  const [minutes, setMinutes] = useState(15)
  const [start,setStart]=useState('')
  const [end,setEnd]=useState('')
  const [execute,setExecute]=useState(false)
  const [taskLimit,setTasks]=useState(1)
  const [requestLimit,setRequests]=useState(2)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const state = useQuery({ queryKey:['dot-session'], queryFn:()=>manage('status'), enabled:isDesktopSession, refetchInterval:5000, retry:false })
  const projects = useQuery({queryKey:['dot-projects'], queryFn:api.projects, enabled:opened})
  const users = useQuery({queryKey:['dot-accounts'], queryFn:api.accounts, enabled:opened})
  if (!isDesktopSession) return null
  const status = state.data
  const active = status?.active
  const choices = projects.data?.projects.filter(p=>p.team_id) ?? []
  const toggle = (values:number[], id:number) => values.includes(id) ? values.filter(v=>v!==id) : [...values,id]
  async function submit() {
    setBusy(true)
    setError('')
    try {
      const bindings = choices.filter(p=>selected.includes(p.id)).map(p=>[p.id,p.team_id])
      await manage(active?'revoke':'enable',{ bindings, accounts, mode, execute, taskLimit, requestLimit, ...(active || minutes ? {minutes} : {start:new Date(start).toISOString(),end:new Date(end).toISOString()}) })
      await state.refetch()
      setMode('read');setExecute(false);setMinutes(15)
      setAccounts([])
      setSelected([])
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }
  return <>
    <button className="btn" onClick={()=>{setOpened(true);dialog.current?.showModal();void state.refetch()}}>
      {active ? 'Dot · 已授权' : 'Dot 控制'}
    </button>
    <dialog style={{maxHeight:'85dvh',maxWidth:'94vw',overflowY:'auto',overflowWrap:'anywhere'}} ref={dialog} onClose={()=>setOpened(false)} className="m-auto w-[460px] max-h-[80vh] overflow-auto rounded-xl border border-border bg-bg p-6 text-sm text-text shadow-xl backdrop:bg-black/40">
      <h2 className="text-base font-semibold">Dot 本机控制</h2>
      <p className="my-3 text-text-muted">仅授权可信本机用户。默认不允许执行。重启失效。撤销后，已提交的任务和指令保留。</p>
      {state.isError ? <p role="alert">无法获取授权状态，请重启桌面端。</p> : active ?
        <div className="space-y-2"><p>{status.scheduled?'等待生效':'已生效'} · {new Date(status.start).toLocaleString()} 至 {new Date(status.end).toLocaleString()}</p>
          <p>{status.execute? `可执行 · 剩余 ${status.tasks} 个任务、${status.requests} 次 CLI 启动`:'禁止执行'}</p><p>距到期 {status.seconds} 秒 · {status.mode === 'control'?'调度与纠偏':status.mode==='write'?'任务管理':'只读'}</p>
          <p>项目编号 {status.projects.join(', ')}</p><p>账户编号 {status.accounts.join(', ') || '未授权'}</p></div> :
        <div className="space-y-3">
          <h3>项目与已绑定团队</h3>
          {!choices.length && <p>请先创建项目并绑定团队。</p>}
          {choices.map(p=><label key={p.id} className="block"><input type="checkbox" checked={selected.includes(p.id)} onChange={()=>setSelected(toggle(selected,p.id))}/> {p.name} · 团队 #{p.team_id}</label>)}
          <h3>账户模型与用量（可选）</h3>
          {users.data?.accounts.filter(a=>!a.is_mock && a.provider_kind!=="mock").map(a=><label key={a.id} className="block"><input type="checkbox" checked={accounts.includes(a.id)} onChange={()=>setAccounts(toggle(accounts,a.id))}/> {a.label}</label>)}
          <select aria-label="控制权限" className="btn" value={mode} onChange={e=>{setMode(e.target.value);setExecute(false)}}>
            <option value="read">只读</option><option value="write">草稿、审查与取消</option><option value="control">任务管理、调度与纠偏</option>
          </select>
          <select aria-label="有效期" className="btn" value={minutes} onChange={e=>setMinutes(Number(e.target.value))}>
            {[1,5,15,30,60,1440,10080,43200,0].map((v,i)=><option key={v} value={v}>{["1 分钟","5 分钟","15 分钟","30 分钟","1 小时","1 天","1 周","1 个月（30 天）","自定义"][i]}</option>)}
          </select>
          {!minutes && <div>本机时间，最长 31 天
            <label className="block">开始 <input type="datetime-local" step="1" value={start} onChange={e=>setStart(e.target.value)}/></label>
            <label className="block">结束 <input type="datetime-local" step="1" value={end} onChange={e=>setEnd(e.target.value)}/></label></div>}
          {mode!=='read' && <label className="block"><input type="checkbox" checked={execute} onChange={e=>setExecute(e.target.checked)}/> 另行允许启动本次授权内的新单文件草稿（不含合并、发布或付费 API）</label>}
          {execute && <div>请勾选开发与审查账户。每任务预留两次 CLI 启动，可能消耗订阅额度或积分，次数不能限制金额。
            <label className="block">任务上限 <input type="number" min="1" max="10" value={taskLimit} onChange={e=>setTasks(Number(e.target.value))}/></label>
            <label className="block">启动上限 <input type="number" min="2" max="20" value={requestLimit} onChange={e=>setRequests(Number(e.target.value))}/></label></div>}
          {mode!=='read' && <p>可取消 Dot 创建的任务。调度与纠偏还允许调整待执行任务，并可能增加运行中的模型用量。</p>}
        </div>}
      {error && <p role="alert">{error}</p>}
      <div className="mt-5 flex justify-end gap-2"><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button>
      <button className="btn btn-primary" disabled={busy||!status||state.isError||(!active&&!selected.length)} onClick={submit}>{active?'立即撤销':'开启授权'}</button></div>
    </dialog>
  </>
}
