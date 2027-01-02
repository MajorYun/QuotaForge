import { useState, useRef, useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../lib/api'
import { togglePoolGroup, canTogglePoolGroup } from '../../lib/ceoModelPool'
import { isDesktopSession } from '../../lib/desktopSession'
import { CeoRoutinePanel, useRoutineStatus } from './CeoRoutinePanel'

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
  const [legacy, setLegacy] = useState(false)
  const routine = useRoutineStatus()
  const seenPending = useRef<string>()
  useEffect(()=>{
    const pending = routine.data?.pending
    if (routine.isError || !pending || pending.expires*1000<=Date.now() || seenPending.current===pending.id) return
    seenPending.current = pending.id
    if(dialog.current && !dialog.current.open){setOpened(true);dialog.current.showModal()}
  },[routine.data?.pending,routine.isError])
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
    <button className="btn" onClick={()=>{setOpened(true);dialog.current?.showModal();void state.refetch();void routine.refetch()}}>
      奶龙授权{!routine.isError && routine.data?.pending && <span className="ml-1 rounded bg-accent-soft px-1.5 py-0.5 text-xs font-semibold text-accent">待确认</span>}
    </button>
    <dialog style={{maxHeight:'85dvh',maxWidth:'94vw',overflowY:'auto',overflowWrap:'anywhere'}} ref={dialog} onClose={()=>{setOpened(false);setLegacy(false)}} className="m-auto w-[560px] max-h-[80vh] overflow-auto rounded-xl border border-border bg-bg p-6 text-sm text-text shadow-xl backdrop:bg-black/40">
      <h2 className="text-base font-semibold">奶龙授权</h2>
      {opened && <CeoRoutinePanel status={routine}/>}
      <details className="mt-4" open={legacy} onToggle={event=>setLegacy(event.currentTarget.open)}><summary>高级：旧版单项目授权（v2，独立功能）</summary>
      {opened && legacy && <CeoPanel/>}</details>
      <details className="mt-4"><summary>旧版 Dot 本机授权（独立功能）</summary>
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
      {error && <p role="alert">{error}</p>}
      <div className="mt-5 flex justify-end gap-2"><button className="btn btn-primary" disabled={busy||!status||state.isError||(!active&&(!selected.length||(!minutes&&!end)))} onClick={submit}>{active?'立即撤销旧授权':'开启旧授权'}</button></div></details>
      <div className="mt-4 flex justify-end"><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button></div>
    </dialog>
  </>
}

type Grant = {active:boolean;target:string;persistent:boolean;id:string;client:string;project:number;team:number;end:number;ops:string[];pairs?:number[][]}
type Eligibility = {ready:true;models:{label:string;execution_error:string|null}[]}
type Profile = 'read'|'manage'|'execute'
const labels = {read:'只读查看',manage:'团队管理与规划',execute:'管理与执行开发'}
const descriptions = {
  read:'查看任务、进度、脱敏结果和所选账号用量，不修改内容或运行模型。',
  manage:'管理空闲团队、角色和提示词，创建和改派草稿，可选已有 API 模型，仅绑定不付费执行。',
  execute:'有限技术试用：一次授权后可下发小型隔离任务、停止运行、在空闲时调整模型和提示词。需要开发、安全工程师、代码审查三种独立角色，每项最多三次官方订阅调用。暂不支持付费 API 执行、持续插话/恢复、任意工程指令、自动合并或发布。',
}
const plans = ['draft','card','adjust','reassign','pause','stop','repair']
const management = ['bind','prompt','team_create']
function scopeName(ops:string[]) {
  return ops.includes('execute') ? (ops.some(op=>management.includes(op))?labels.execute:'执行开发') :
    ops.some(op=>[...plans,...management].includes(op))?labels.manage:labels.read
}
async function ceo<T>(action:string,fields={}) : Promise<T> {
  const res=await fetch('/api/desktop/ceo',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...fields})})
  const data=await res.json()
  if(!res.ok) throw new Error(data.error||'授权失败')
  return data
}
function CeoPanel() {
  const grant=useQuery({queryKey:['ceo-grant'],queryFn:()=>ceo<Grant>('status'),refetchInterval:5000,retry:false})
  const projects=useQuery({queryKey:['dot-projects'],queryFn:api.projects})
  const accounts=useQuery({queryKey:['dot-accounts'],queryFn:api.accounts})
  const providers=useQuery({queryKey:['ceo-providers'],queryFn:api.providers})
  const [profile,setProfile]=useState<Profile>('read')
  const [projectId,setProject]=useState('')
  const [minutes,setMinutes]=useState(0)
  const [selected,setSelected]=useState<string[]>([])
  const [persist,setPersist]=useState(false)
  const [edits,setEdits]=useState('')
  const [test,setTest]=useState(false)
  const [limit,setLimit]=useState(1)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [challenge,setChallenge]=useState('')
  const [proof,setProof]=useState('')
  const [notice,setNotice]=useState('')
  const [eligibility,setEligibility]=useState<Eligibility>()
  const g=grant.data
  const choices=projects.data?.projects.filter(p=>p.team_id&&p.status==='active')??[]
  const project=choices.find(p=>String(p.id)===projectId)??(choices.length===1?choices[0]:undefined)
  const shown=choices.find(p=>p.id===g?.project)
  const groups=(accounts.data?.accounts??[]).filter(a=>!a.is_mock&&a.status==='active'&&(
      (!a.has_credential&&((a.provider_kind==='codex'&&a.auth_mode==='chatgpt_login')||(a.provider_kind==='workbuddy'&&a.auth_mode==='cli_login')))
      || (profile!=='execute'&&a.has_credential&&a.auth_mode==='api_key'&&['codex','openai_compatible'].includes(a.provider_kind||''))
    )).map(a=>({id:a.id,label:a.label+(a.has_credential?'（付费 API，仅管理）':'（官方订阅）'),
      models:(providers.data?.providers.find(p=>p.id===a.provider_id&&p.enabled)?.models??[])
        .filter(m=>m.available).map(m=>({key:a.id+':'+m.id,label:a.label+' · '+m.display_name,name:m.display_name}))}))
    .filter(g=>g.models.length)
  const models=groups.flatMap(g=>g.models)
  const selectedNow=selected.filter(k=>models.some(m=>m.key===k))

  function clearError(){setError('');setEligibility(undefined)}
  function scope(){
    const execute=profile==='execute'
    return {project:project?.id,team:project?.team_id,minutes,persistent:minutes===0||persist,
      ops:['tasks','status','roles','models','usage','events','evidence','schedule',...(profile!=='read'?[...plans,...management]:[]),...(execute?['execute']:[])],
      edits:execute?edits.split(/\r?\n/).map(s=>s.trim()).filter(Boolean):[],profiles:execute&&test?['python-project']:[],
      pairs:selectedNow.map(v=>v.split(':').map(Number)),...(execute?{taskLimit:limit,requestLimit:limit*3}:{})}
  }
  async function preflight(){const fields=scope();setEligibility(await ceo<Eligibility>('preflight',fields));return fields}
  async function issue(){
    setBusy(true);setError('');setNotice('')
    try{await preflight();setChallenge(JSON.stringify(await ceo('challenge')));setProof('')}
    catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  async function revoke(){
    setBusy(true);setError('')
    try{await ceo('revoke');setChallenge('');setProof('');setEligibility(undefined);setNotice('授权已撤销');await grant.refetch()}
    catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  async function pair(){
    setBusy(true);setError('')
    try{
      const answer=JSON.parse(proof)
      if(!answer||typeof answer.public!=='string'||!/^[0-9a-f]{64}$/.test(answer.public)
          ||typeof answer.fingerprint!=='string'||!/^[0-9a-f]{64}$/.test(answer.fingerprint)
          ||typeof answer.proof!=='string'||!/^[0-9a-f]{128}$/.test(answer.proof)){
        setError('请粘贴客户端返回的完整配对证明');return
      }
      const fields=await preflight()
      const names=models.filter(m=>selectedNow.includes(m.key)).map(m=>m.label)
      if(!window.confirm(['仅在与可信签名端显示的指纹一致时确认。',answer.fingerprint,'项目：'+project?.name,
        '团队：'+(project?.team_name||'已绑定团队'),'权限：'+labels[profile],descriptions[profile],
        '期限：'+(minutes?minutes+' 分钟':'持续至撤销'),'重启后保留：'+(fields.persistent?'是':'否'),
        '账号与模型：'+(names.join('、')||'未选择'),
        ...(fields.edits.length?['允许修改已有文件：'+fields.edits.join('、')]:[]),
        ...(fields.profiles.length?['运行已审查的项目测试'] : []),
        ...(profile==='execute'?['任务上限：'+limit+'；模型调用上限：'+limit*3]:[])].join('\n')))return
      await ceo('pair',{...fields,public:answer.public,fingerprint:answer.fingerprint,proof:answer.proof})
      setChallenge('');setProof('');setNotice('配对成功');await grant.refetch()
    }catch(e){setError(e instanceof SyntaxError?'配对证明格式不完整，请重新粘贴':e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  return <section className="space-y-3">
    {grant.isError?<button className="btn" disabled={busy} onClick={revoke}>清除失效授权</button>:g?.active?
      <div className="space-y-2">
        <p>已连接 · {scopeName(g.ops)} · {g.end?new Date(g.end*1000).toLocaleString()+' 到期':'持续至撤销'}</p>
        <p>{shown?.name||'项目尚未加载'} · {shown?.team_name||'已绑定团队'}{g.persistent?' · 跨重启保留':''}</p>
        <p>账号与模型：{models.filter(m=>g.pairs?.some(p=>p.join(':')===m.key)).map(m=>m.label).join('、')||'未选择或不可用'}</p>
        <button className="btn" disabled={busy} onClick={revoke}>立即撤销授权</button>
        <details><summary>连接诊断（排查时使用）</summary><div className="break-all"><p>目标 {g.target}</p><p>公钥指纹 {g.client}</p><p>授权编号 {g.id}</p><p>项目 ID {g.project} · 团队 ID {g.team}</p><p>{g.ops.join(' · ')}</p></div></details>
      </div>:
      <form className="space-y-3" onSubmit={e=>{e.preventDefault();if(challenge&&proof.trim())void pair()}}>
        <label className="block">项目与团队<select className="btn ml-2" value={project?.id??''} onChange={e=>{setProject(e.target.value);clearError()}}>
          <option value="">选择项目与团队</option>{choices.map(p=><option key={p.id} value={p.id}>{p.name} · {p.team_name||'已绑定团队'}</option>)}</select></label>
        <label className="block">授予权限<select className="btn ml-2" value={profile} onChange={e=>{setProfile(e.target.value as Profile);clearError()}}>
          {Object.entries(labels).map(([k,label])=><option key={k} value={k}>{label}</option>)}</select></label>
        <p className="text-text-muted">{descriptions[profile]}</p>
        <label className="block">授权时长<select className="btn ml-2" value={minutes} onChange={e=>{setMinutes(Number(e.target.value));clearError()}}>
          {[0,15,60,1440,10080,43200].map((n,i)=><option value={n} key={n}>{['持续至撤销','15 分钟','1 小时','1 天','1 周','30 天'][i]}</option>)}</select></label>
        {minutes===0?<p>重启后仍保留授权，可随时撤销。</p>:<label className="block"><input type="checkbox" checked={persist} onChange={e=>{setPersist(e.target.checked);clearError()}}/>跨重启保留授权</label>}
        <details open={profile!=='read'||undefined}><summary>账号与模型（已选 {selectedNow.length}/24）</summary>
          <p className="my-1 text-text-muted">按账号一键选择当前可用模型。新发现模型不自动授权，付费 API 只允许管理模式绑定。</p>
          <div className="max-h-48 overflow-auto space-y-2">
          {groups.map(group=>{const keys=group.models.map(m=>m.key);const all=keys.every(k=>selectedNow.includes(k));return <div key={group.id} className="rounded border border-border p-2">
            <button type="button" className="btn w-full text-left whitespace-normal" disabled={!canTogglePoolGroup(selectedNow,keys)} onClick={()=>{setSelected(togglePoolGroup(selectedNow,keys));clearError()}}>{all?'取消':'选择'} {group.label} 全部 {keys.length} 个模型</button>
            {group.models.map(m=><label className="block break-all" key={m.key}><input type="checkbox" aria-label={m.label} checked={selectedNow.includes(m.key)} disabled={selectedNow.length>=24&&!selectedNow.includes(m.key)} onChange={e=>{setSelected(e.target.checked?[...selectedNow,m.key]:selectedNow.filter(k=>k!==m.key));clearError()}}/> {m.name}</label>)}
          </div>})}
          {!models.length&&<p>尚无可选账号。请先登录、配置模型并检查连接。</p>}</div></details>
        {profile==='execute'&&<details open><summary>有限试用范围（默认只新增白名单文本文件）</summary>
          <p className="text-text-muted">每项最多 8 个文件；已有文件需要提前批准并锁定基线，单文件最多 32 KiB。仅支持受限文本变更及指定测试脚本；审计通过后仍需你验收合并。</p>
          <label className="block">允许修改的已有文件（最多 8 个，每行一条路径）<textarea value={edits} className="input w-full" onChange={e=>{setEdits(e.target.value);clearError()}}/></label>
          <label className="block"><input type="checkbox" checked={test} onChange={e=>{setTest(e.target.checked);clearError()}}/>运行已审查并提交的 tests/qf_verify.py（以本机用户权限运行）</label>
          <label>任务上限（含返工）<input type="number" min="1" max="6" value={limit} onChange={e=>{setLimit(Number(e.target.value));clearError()}}/></label></details>}
        {eligibility?.models.filter(m=>m.execution_error).map((m,i)=><p key={i}>{m.label}：{m.execution_error}</p>)}
        <button type="button" className="btn" disabled={busy||!project||!g} onClick={issue}>{challenge?'重新检查并生成配对码':'检查范围并生成配对码'}</button>
        {challenge&&<div className="space-y-2">
          <p>把 3 分钟有效的配对码交给可信签名端，再粘贴证明；不要粘贴私钥。</p>
          <button type="button" className="btn" onClick={async()=>{try{await navigator.clipboard.writeText(challenge);setNotice('已复制配对码')}catch{setNotice('请选中下方配对码复制')}}}>复制配对码</button>
          <code className="block select-text break-all">{challenge}</code>
          <label className="block">配对证明<textarea className="input w-full" value={proof} onChange={e=>setProof(e.target.value)} autoComplete="off"/></label>
          <button type="submit" className="btn btn-primary" disabled={busy||!proof.trim()}>确认配对并授权</button></div>}
      </form>}
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
  </section>
}
