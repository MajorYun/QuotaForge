import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, errorMessage } from '../lib/api'
import type { BudgetUnit } from '../lib/types'

const units: Record<BudgetUnit,string> = { credits: '积分', tokens: 'Token', usd: '美元（USD）' }
const scopes: Record<string,string> = { global:'全局', project:'项目', account:'账号', task:'任务', role:'角色', model:'模型' }
const windows: Record<string,string> = { total:'不重置', day:'每日 UTC', month:'每月 UTC' }
const labels = Object.entries(units) as [BudgetUnit,string][]

/** Owner-managed reservations. Never present declared upper bounds as a provider billing guarantee. */
export function BudgetPanel() {
  const data = useQuery({queryKey:['budget-overview'],queryFn:api.budgets})
  const projects = useQuery({queryKey:['budget-projects'],queryFn:api.projects})
  const accounts = useQuery({queryKey:['budget-accounts'],queryFn:api.accounts})
  const tasks = useQuery({queryKey:['budget-tasks'],queryFn:()=>api.tasks()})
  const providers = useQuery({queryKey:['budget-providers'],queryFn:api.providers})
  const [scope,setScope] = useState('global')
  const [scopeId,setScopeId] = useState('')
  const [unit,setUnit] = useState<BudgetUnit>('credits')
  const [period,setPeriod] = useState('total')
  const [cap,setCap] = useState('')
  const [provider,setProvider] = useState('')
  const [reserveUnit,setReserveUnit] = useState<BudgetUnit>('credits')
  const [bound,setBound] = useState('')
  const [call,setCall] = useState('')
  const [actual,setActual] = useState('')
  const [evidence,setEvidence] = useState('')
  const [busy,setBusy] = useState(false)
  const [feedback,setFeedback] = useState('')
  const [error,setError] = useState('')
  const targets = scope==='project' ? projects.data?.projects?.map(p=>({id:p.id,label:p.name})) :
    scope==='account' ? accounts.data?.accounts?.map(a=>({id:a.id,label:a.label})) :
    scope==='task' ? tasks.data?.tasks?.map(t=>({id:t.id,label:t.title})) : []
  const providerOptions=providers.data?.providers.filter(p=>!p.is_mock)
  async function save(fn:()=>Promise<unknown>,message:string) {
    setBusy(true);setError('');setFeedback('')
    try {await fn();await data.refetch();setFeedback(message)}
    catch(err){setError(errorMessage(err))}finally{setBusy(false)}
  }
  const targetLabel=(s:string,id:string) => {
    const i=Number(id)
    return s==='project'?projects.data?.projects.find(p=>p.id===i)?.name:
      s==='account'?accounts.data?.accounts.find(a=>a.id===i)?.label:
      s==='task'?tasks.data?.tasks.find(t=>t.id===i)?.title:undefined
  }
  return <section className="panel overflow-hidden">
    <div className="panel-head"><h2 className="panel-title">预算与待结算用量</h2></div>
    <div className="space-y-4 px-4 py-3.5 text-xs">
      <p className="text-text-muted">预算在派发前预占。缺少上界时停止派发；0 表示禁止消费。CLI 的估算预占不是服务商保证的账单上限，未报用量保留待核对。</p>
      {data.isError&&<p role="alert">读取预算失败：{errorMessage(data.error)}</p>}
      {data.isPending&&<p role="status">正在加载预算…</p>}
      <form className="space-y-2" onSubmit={e=>{e.preventDefault()
        const amount=cap.trim()===''?null:Number(cap)
        if(amount!==null&&(!Number.isFinite(amount)||amount<0)){setError('预算须为非负数');return}
        if(!window.confirm(amount===null?'确认取消该预算上限？未决预占保留。':'确认保存该层预算？'))return
        void save(()=>api.setBudgetPolicy({scope,scopeId:scope==='global'?null:Number(scopeId),unit,window:period,cap:amount,confirmed:true}),'预算已保存')
      }}>
        <h3 className="font-medium">设置预算上限</h3>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label>范围<select className="input w-full" aria-label="预算范围" value={scope} onChange={e=>{setScope(e.target.value);setScopeId('')}}>{['global','project','account','task'].map(k=><option key={k} value={k}>{scopes[k]}</option>)}</select></label>
          {scope!=='global'&&<label>预算对象<select className="input w-full" aria-label="预算对象" value={scopeId} onChange={e=>setScopeId(e.target.value)} required><option value="">选择</option>{targets?.map(t=><option value={t.id} key={t.id}>{t.label}</option>)}</select></label>}
          <label>计量单位<select className="input w-full" value={unit} onChange={e=>setUnit(e.target.value as BudgetUnit)}>{labels.map(([k,l])=><option value={k} key={k}>{l}</option>)}</select></label>
          <label>周期<select className="input w-full" value={period} onChange={e=>setPeriod(e.target.value)}>{Object.entries(windows).map(([k,l])=><option value={k} key={k}>{l}</option>)}</select></label>
          <label>上限（留空取消）<input className="input w-full" aria-label="预算上限" type="number" min="0" step="any" value={cap} onChange={e=>setCap(e.target.value)}/></label>
        </div>
        <button className="btn" disabled={busy||data.isError||(scope!=='global'&&!scopeId)}>保存预算</button>
      </form>
      <div className="space-y-1">{data.data?.policies.map(p=><div key={p.id} className="break-all rounded border border-border p-2">
        {scopes[p.scope]} {targetLabel(p.scope,p.scopeId)||p.scopeId} · {units[p.unit]} · {windows[p.window]||p.window} · {p.cap===null?'未配置':p.cap}{p.frozen?' · 待核对，已冻结':''}
      </div>)}{data.data?.policies.length===0&&<p className="text-text-muted">未配置预算策略。</p>}</div>
      <form className="space-y-2 border-t border-border pt-3" onSubmit={e=>{e.preventDefault()
        const amount=bound.trim()===''?null:Number(bound)
        if(amount!==null&&(!Number.isFinite(amount)||amount<=0)){setError('预占值须为正数');return}
        const next={...(data.data?.bounds[provider]||{})}
        if(amount===null)delete next[reserveUnit];else next[reserveUnit]=amount
        if(!window.confirm('确认该单次运行预占估算？实际可能超出，外部平台不保证硬上限。'))return
        void save(()=>api.setBudgetBounds({providerId:Number(provider),bounds:next,confirmed:true}),'平台预占估算已保存')
      }}>
        <h3 className="font-medium">单次运行预占估算</h3>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label>平台<select className="input w-full" value={provider} required onChange={e=>{setProvider(e.target.value);setBound(String(data.data?.bounds[e.target.value]?.[reserveUnit]??''))}}><option value="">选择平台</option>{providerOptions?.map(p=><option key={p.id} value={p.id}>{p.display_name}</option>)}</select></label>
          <label>单位<select className="input w-full" value={reserveUnit} onChange={e=>{const next=e.target.value as BudgetUnit;setReserveUnit(next);setBound(String(data.data?.bounds[provider]?.[next]??''))}}>{labels.map(([k,l])=><option value={k} key={k}>{l}</option>)}</select></label>
          <label>预占值（留空清除）<input className="input w-full" type="number" min="0" step="any" value={bound} onChange={e=>setBound(e.target.value)}/></label>
        </div><button className="btn" disabled={busy||!provider||!data.data}>保存预占估算</button>
      </form>
      <form className="space-y-2 border-t border-border pt-3" onSubmit={e=>{e.preventDefault()
        const amount=Number(actual)
        if(!actual.trim()||!Number.isFinite(amount)||amount<0||evidence.trim().length<3){setError('填写服务商确认的实际量及依据');return}
        if(!window.confirm('确认你已核对实际用量？该操作会写入手工对账记录并清理该次未决预占。'))return
        void save(()=>api.reconcileBudget({callId:call,actual:amount,evidence,confirmed:true}),'对账完成')
      }}>
        <h3 className="font-medium">待结算预占</h3>
        {data.data?.pending.length===0?<p className="text-text-muted">当前没有待核对预占。</p>:<>
        <label>运行<select className="input w-full" value={call} onChange={e=>setCall(e.target.value)} required><option value="">选择未决记录</option>{data.data?.pending.map(r=><option key={r.callId} value={r.callId}>{r.callId} · 预占 {r.reserved} · 已报 {r.reported} · {units[r.unit]||r.unit}</option>)}</select></label>
        <label className="block">服务商实际量<input type="number" className="input w-full" min="0" step="any" value={actual} onChange={e=>setActual(e.target.value)} required/></label>
        <label className="block">核对依据（不要填写密钥）<input className="input w-full" maxLength={250} value={evidence} onChange={e=>setEvidence(e.target.value)} required/></label>
        <button className="btn" disabled={busy||!call||!data.data?.pending.some(r=>r.callId===call)}>人工核对并结算</button></>}
      </form>
      {feedback&&<p role="status" className="text-success">{feedback}</p>}{error&&<p role="alert" className="text-danger">{error}</p>}
    </div>
  </section>
}
