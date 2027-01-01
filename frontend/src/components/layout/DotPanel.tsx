import { useState, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import { isDesktopSession } from '../../lib/desktopSession'

type State = { scheduled:boolean; start:string; end:string; execute:boolean; tasks:number; requests:number; active: boolean; projects: number[]; accounts: number[]; seconds: number; mode: string }
async function manage(action: string, data = {}): Promise<State> {
  const response = await fetch('/api/desktop/dot', {
    method: 'POST', headers: { 'Content-Type':'application/json' }, body: JSON.stringify({ action, ...data }),
  })
  if (!response.ok) throw new Error((await response.json()).error || '请核对项目、团队和系统凭据管理器')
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
      await manage(active?'revoke':'enable',{ bindings, accounts, mode, execute, taskLimit, requestLimit, ...(active || minutes ? {minutes} : {start:(start ? new Date(start) : new Date()).toISOString(),end:new Date(end).toISOString()}) })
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
            <label className="block">开始（留空立即生效） <input type="datetime-local" step="1" value={start} onChange={e=>setStart(e.target.value)}/></label>
            <label className="block">结束 <input type="datetime-local" step="1" value={end} onChange={e=>setEnd(e.target.value)}/></label></div>}
          {mode!=='read' && <label className="block"><input type="checkbox" checked={execute} onChange={e=>setExecute(e.target.checked)}/> 另行允许启动本次授权内的新单文件草稿（不含合并、发布或付费 API）</label>}
          {execute && <div>请勾选开发与审查账户。每任务预留两次 CLI 启动，可能消耗订阅额度或积分，次数不能限制金额。
            <label className="block">任务上限 <input type="number" min="1" max="10" value={taskLimit} onChange={e=>setTasks(Number(e.target.value))}/></label>
            <label className="block">启动上限 <input type="number" min="2" max="20" value={requestLimit} onChange={e=>setRequests(Number(e.target.value))}/></label></div>}
          {mode!=='read' && <p>可取消 Dot 创建的任务。调度与纠偏还允许调整待执行任务，并可能增加运行中的模型用量。</p>}
        </div>}
      {opened && <CeoPanel/>}
      {error && <p role="alert">{error}</p>}
      <div className="mt-5 flex justify-end gap-2"><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button>
      <button className="btn btn-primary" disabled={busy||!status||state.isError||(!active&&(!selected.length||(!minutes&&!end)))} onClick={submit}>{active?'立即撤销':'开启授权'}</button></div>
    </dialog>
  </>
}

type Grant = {target:string; persistent:boolean; active:boolean; id:string; client:string; project:number; team:number; end:number; ops:string[]}
async function ceo(action:string, fields = {}):Promise<Grant> {
  const res = await fetch('/api/desktop/ceo', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action,...fields})})
  const data = await res.json()
  if (!res.ok) throw new Error(data.error || '授权失败')
  return data
}

function CeoPanel() {
  const grant = useQuery({queryKey:['ceo-grant'],queryFn:()=>ceo('status'),refetchInterval:5000,retry:false})
  const projects = useQuery({queryKey:['dot-projects'],queryFn:api.projects})
  const accounts = useQuery({queryKey:['dot-accounts'],queryFn:api.accounts})
  const providers = useQuery({queryKey:['ceo-providers'],queryFn:api.providers})
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [challenge,setChallenge] = useState('')
  const [proof,setProof] = useState('')
  const g = grant.data
  let fingerprint = ''
  try {
    const value = JSON.parse(proof).fingerprint
    if (typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)) fingerprint = value
  } catch { /* incomplete paste */ }
  async function challengeClient() {
    setError('')
    setProof('')
    try { setChallenge(JSON.stringify(await ceo('challenge'))) }
    catch(e) {setError(String(e))}
  }
  async function submit(form:FormData) {
    setBusy(true)
    setError('')
    try {
      if (g?.active) await ceo('revoke')
      else {
        const project = projects.data?.projects.find(p=>p.id===Number(form.get('project')))
        const ops = ['tasks','status','roles','models','usage','events','evidence','schedule']
        if (form.has('manage')) ops.push('bind','prompt','team_create')
        if (form.has('plan') || form.has('execute')) ops.push('draft','card','adjust','reassign','pause','stop','repair')
        const limit = Number(form.get('limit'))
        if (form.has('execute')) ops.push('execute')
        const answer = JSON.parse(proof)
        const edits = String(form.get('edits')).split(/\r?\n/).map(s=>s.trim()).filter(Boolean)
        const profiles = form.has('test') ? ['python-project'] : []
        if (!fingerprint || !window.confirm('请对照独立客户端指纹确认配对\n'+fingerprint+'\n项目 '+project?.name+'\n'+ops.join(', ')+'\n'+edits.join('\n')+'\n'+profiles.join())) return
        await ceo('pair',{project:project?.id,team:project?.team_id,public:answer.public,proof:answer.proof,fingerprint,ops,
          edits,profiles,persistent:form.has('persistent'),
          pairs:form.getAll('pair').map(v=>String(v).split(':').map(Number)),minutes:Number(form.get('minutes')),
          ...(form.has('execute') ? {taskLimit:limit,requestLimit:limit*3} : {})})
      }
      await grant.refetch()
    } catch(e) {setError(String(e))} finally {setBusy(false)}
  }
  return <details open={!!g?.active} className="mt-3">
    <summary>独立 CEO v2 配对 · {g?.active?'已授权':'默认关闭'}</summary>
    <form className="space-y-2 break-all" onSubmit={e=>{e.preventDefault();void submit(new FormData(e.currentTarget))}}>
      {g?.active ? <>
        <p>项目 #{g.project} · 团队 #{g.team} · {g.end ? new Date(g.end*1000).toLocaleString()+' 到期' : '持续至撤销'} · {g.persistent?'跨重启':'仅本次'}</p>
        <p>目标 {g.target}</p>
        <p>公钥指纹 {g.client}</p><p>授权编号 {g.id}</p><p>{g.ops.join(' · ')}</p>
      </> : <>
        <p>将挑战交给独立签名客户端。仅粘贴公钥证明，切勿填写私钥。可读任务、角色、脱敏证据和所选账户用量。与 Dot 授权分别撤销。</p>
        <button type="button" className="btn" onClick={challengeClient}>生成一次性挑战（3 分钟）</button>
        {challenge && <p className="select-text">{challenge}</p>}
        <textarea className="input w-full" required value={proof} onChange={e=>setProof(e.target.value)} placeholder="粘贴 proof 命令输出的 JSON" autoComplete="off"/>
        <p>请独立核对公钥指纹 {fingerprint}</p>
        <select name="project" className="btn" required defaultValue="">
          <option value="">选择项目与团队</option>
          {projects.data?.projects.filter(p=>p.team_id).map(p=><option key={p.id} value={p.id}>{p.name} · #{p.team_id}</option>)}
        </select>
        <select name="minutes" className="btn" aria-label="配对时长">{[15,60,1440,10080,43200].map(m=><option key={m} value={m}>{m} 分钟</option>)}<option value="0">持续至撤销（须勾选跨重启）</option></select>
        <label className="block"><input type="checkbox" name="persistent"/> 在凭据管理器校验下跨重启保留授权及剩余额度</label>
        <div className="max-h-32 overflow-y-auto">
          {accounts.data?.accounts.filter(a=>!a.is_mock && a.status==='active' && !a.has_credential).map(a=>
            providers.data?.providers.find(p=>p.id===a.provider_id)?.models.filter(m=>m.available).map(m=>
              <label className="block" key={a.id+':'+m.id}><input type="checkbox" name="pair" value={a.id+':'+m.id}/> {a.label} · {m.model_key}</label>))}
        </div>
        <label className="block"><input name="manage" type="checkbox"/> 允许新建未绑定团队、修改空闲团队模型与提示词，影响今后任务</label>
        <label className="block"><input name="plan" type="checkbox"/> 允许草稿、改派、调度和停止排队任务</label>
        <label className="block"><input name="execute" type="checkbox"/> 另行允许规划和执行文件任务，含返工、DeepSeek 预审、独立审计和 git diff --check。每任务最多三次 CLI 启动，可能消耗订阅额度或积分，不能合并或发布。</label>
        <label className="block">允许提交给模型并修改的已有文件，每行一个项目相对路径，最多 8 个。留空只允许新增。
          <textarea name="edits" className="input w-full" placeholder="backend/src/example.py"/></label>
        <label className="block"><input type="checkbox" name="test"/> 每次执行必须运行 python-project，使用当前基线 tests/qf_verify.py。此脚本以本机用户权限运行，工作树不提供系统沙箱。仅在已审查脚本及其依赖，且信任其处理模型输出的方式后启用。</label>
        <label>含返工的任务上限 <input name="limit" type="number" min="1" max="6" defaultValue="1" required/></label>
      </>}
      {grant.isError && <button type="button" className="btn" onClick={async()=>{try{await ceo('revoke');await grant.refetch()}catch(e){setError(String(e))}}}>授权校验失败，清除授权</button>}
      {error && <p role="alert">{error}</p>}
      <button type="submit" className="btn" disabled={busy||!g||(!g.active&&(!fingerprint||!challenge))}>{g?.active?'撤销 CEO 授权':'确认配对并授权'}</button>
    </form>
  </details>
}
