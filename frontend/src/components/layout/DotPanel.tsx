import { useState, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import { isDesktopSession } from '../../lib/desktopSession'

type State = { active: boolean; projects: number[]; accounts: number[]; seconds: number; mode: string }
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
      await manage(active?'revoke':'enable',{ bindings, accounts, minutes, mode })
      await state.refetch()
      setMode('read')
      setAccounts([])
      setSelected([])
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }
  return <>
    <button className="btn" onClick={()=>{setOpened(true);dialog.current?.showModal();void state.refetch()}}>
      {active ? 'Dot · 已授权' : 'Dot 控制'}
    </button>
    <dialog ref={dialog} onClose={()=>setOpened(false)} className="m-auto w-[460px] max-h-[80vh] overflow-auto rounded-xl border border-border bg-bg p-6 text-sm text-text shadow-xl backdrop:bg-black/40">
      <h2 className="text-base font-semibold">Dot 本机控制</h2>
      <p className="my-3 text-text-muted">仅授权可信本机用户。新任务仍需确认计划。撤销后，已提交的任务和指令保留。</p>
      {state.isError ? <p role="alert">无法获取授权状态，请重启桌面端。</p> : active ?
        <div className="space-y-2"><p>剩余 {status.seconds} 秒 · {status.mode === 'control'?'调度与纠偏':status.mode==='write'?'任务管理':'只读'}</p>
          <p>项目编号 {status.projects.join(', ')}</p><p>账户编号 {status.accounts.join(', ') || '未授权'}</p></div> :
        <div className="space-y-3">
          <h3>项目与已绑定团队</h3>
          {!choices.length && <p>请先创建项目并绑定团队。</p>}
          {choices.map(p=><label key={p.id} className="block"><input type="checkbox" checked={selected.includes(p.id)} onChange={()=>setSelected(toggle(selected,p.id))}/> {p.name} · 团队 #{p.team_id}</label>)}
          <h3>账户模型与用量（可选）</h3>
          {users.data?.accounts.map(a=><label key={a.id} className="block"><input type="checkbox" checked={accounts.includes(a.id)} onChange={()=>setAccounts(toggle(accounts,a.id))}/> {a.label}</label>)}
          <select aria-label="控制权限" className="btn" value={mode} onChange={e=>setMode(e.target.value)}>
            <option value="read">只读</option><option value="write">草稿、审查与取消</option><option value="control">任务管理、调度与纠偏</option>
          </select>
          <select aria-label="有效期" className="btn" value={minutes} onChange={e=>setMinutes(Number(e.target.value))}>
            {[5,15,30,60].map(v=><option key={v} value={v}>{v} 分钟</option>)}
          </select>
          {mode!=='read' && <p>可取消 Dot 创建的任务。调度与纠偏还允许调整待执行任务，并可能增加运行中的模型用量。</p>}
        </div>}
      {error && <p role="alert">{error}</p>}
      <div className="mt-5 flex justify-end gap-2"><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button>
      <button className="btn btn-primary" disabled={busy||!status||state.isError||(!active&&!selected.length)} onClick={submit}>{active?'立即撤销':'开启授权'}</button></div>
    </dialog>
  </>
}
