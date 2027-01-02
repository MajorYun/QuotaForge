import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { CeoRoutinePanel, useRoutineStatus, type RoutineStatus } from './CeoRoutinePanel'

vi.mock('../../lib/desktopSession',()=>({isDesktopSession:true}))
const fingerprint='a'.repeat(64)
const preview='b'.repeat(64)
const inventory={
  projects:[
    {id:1,name:'项目甲',path:'C:/Projects/a',testAvailable:true},
    {id:2,name:'仅库存项目',path:'C:/Private/b',testAvailable:false},
  ],
  accounts:[
    {id:3,label:'订阅账号',provider:'Codex',execution:true},
    {id:4,label:'仅库存账号',provider:'API',execution:false},
  ],
}
const proposal = {
  projects:[inventory.projects[0]],
  accounts:[inventory.accounts[0]],
  tests:[{id:1,name:'项目甲固定测试',path:'C:/Projects/a/tests/qf_verify.py'}],
  minutes:60,taskLimit:2,
  operations:[{id:'task.execute',label:'执行隔离开发任务'}],
  budget:[{project:1,unit:'tokens',window:'day',cap:12345,label:'每日令牌',previousCap:15000,revision:3}],
  initializations:[{id:'init-one',repo:'https://github.com/example/sample',ref:'stable',branch:'candidate/new',targetPath:'C:/Projects/new',name:'新项目',team:8,teamName:'开发团队'}],
  maintenance:[{id:'maint-one',project:1,branch:'candidate/repair',head:'a'.repeat(40),paths:['backend/app/ceo.py'],reason:'审查授权模块',fixedTests:false as const,manualMerge:true as const}],
}
function mount(trusted: boolean, reject=false, withProposal=true, proposed=proposal) {
  const pending={id:'request-one',fingerprint,trusted,expires:Math.floor(Date.now()/1000)+180,preview,proposal:withProposal?proposed:undefined}
  let state:RoutineStatus={target:'127.0.0.1:8765',device:trusted?{fingerprint}:null,pending,grant:null,inventory}
  const calls:Record<string,unknown>[]=[]
  vi.stubGlobal('fetch',vi.fn(async(url:string,init:RequestInit)=>{
    expect(url).toBe('/api/desktop/ceo-v3')
    const req=JSON.parse(init.body as string)
    calls.push(req)
    if (req.action==='allow') {
      if(reject) return new Response(JSON.stringify({error:'授权范围已失效'}),{status:409})
      state={...state,device:{fingerprint},pending:null,grant:{id:'grant',end:0,remaining:proposal.taskLimit,projects:proposal.projects,accounts:proposal.accounts,tests:proposal.tests.map(t=>t.id),operations:proposal.operations,budget:proposal.budget,initializations:proposal.initializations,maintenance:proposal.maintenance}}
    }
    if (req.action==='deny') state={...state,pending:null}
    if (req.action==='revoke') state={...state,grant:null}
    if (req.action==='forget') state={...state,device:null,grant:null}
    return new Response(JSON.stringify(state))
  }))
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  function Host(){return <CeoRoutinePanel status={useRoutineStatus()}/>}
  render(<QueryClientProvider client={client}><Host/></QueryClientProvider>)
  return {calls,client,setState:(next:RoutineStatus)=>{state=next},getState:()=>state}
}
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks()})

it('shows ONLY the signed complete proposal and allows trusted device with one exact confirmation',async()=>{
  const {calls}=mount(true)
  const allow=await screen.findByRole('button',{name:'允许'})
  expect(allow).toBeEnabled()
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument()
  expect(screen.getByText('C:/Projects/a')).toBeVisible()
  expect(screen.getByText('订阅账号 · Codex')).toBeVisible()
  expect(screen.getByText('C:/Projects/a/tests/qf_verify.py')).toBeVisible()
  expect(screen.getByText(/以下指定脚本以本机用户权限运行/)).toBeVisible()
  expect(screen.getByText('执行隔离开发任务')).toBeVisible()
  expect(screen.getByText(/每日令牌：新上限 12345 令牌/)).toBeVisible()
  expect(screen.getByText(/原上限：15000 令牌/)).toBeVisible()
  expect(screen.getByText('原策略版本：3')).toBeVisible()
  expect(screen.getByText(/项目预算策略持续生效/)).toBeVisible()
  expect(screen.getByText(/期限：60 分钟/)).toBeVisible()
  expect(screen.getByText('开发任务与显式重审共享上限：2 次')).toBeVisible()
  expect(screen.getByText('仓库：https://github.com/example/sample')).toBeVisible()
  expect(screen.getByText('来源 Git 引用：stable')).toBeVisible()
  expect(screen.getByText('新建本地候选分支：candidate/new')).toBeVisible()
  expect(screen.getByText('项目名称：新项目')).toBeVisible()
  expect(screen.getByText('团队：开发团队（编号 8）')).toBeVisible()
  expect(screen.getByText('初始化申请编号：init-one')).toBeVisible()
  expect(screen.getByText('候选分支：candidate/repair')).toBeVisible()
  expect(screen.getByText('锁定提交：'+'a'.repeat(40))).toBeVisible()
  expect(screen.getByText('此维护不允许执行指定测试，成果必须人工审查并合并。')).toBeVisible()
  expect(screen.getByText('维护申请编号：maint-one')).toBeVisible()
  expect(screen.getByText('目标：C:/Projects/new')).toBeVisible()
  expect(screen.getByText('backend/app/ceo.py')).toBeVisible()
  expect(screen.getByText('原因：审查授权模块')).toBeVisible()
  expect(screen.queryByText('仅库存项目')).not.toBeInTheDocument()
  expect(screen.queryByText('仅库存账号')).not.toBeInTheDocument()
  fireEvent.click(allow)
  await screen.findByText('日常管理已授权')
  expect(screen.getByText('锁定提交：'+'a'.repeat(40))).toBeVisible()
  expect(screen.getByText('来源 Git 引用：stable')).toBeVisible()
  expect(screen.getByText(/原上限：15000 令牌/)).toBeVisible()
  expect(calls.filter(c=>c.action!=='status')).toEqual([{action:'allow',pending:'request-one',fingerprint,preview}])
  fireEvent.click(screen.getByRole('button',{name:'立即撤销日常授权'}))
  await screen.findByText(/已信任设备，当前未授权/)
  expect(calls.filter(c=>c.action!=='status').map(c=>c.action)).toEqual(['allow','revoke'])
  vi.spyOn(window,'confirm').mockReturnValueOnce(true)
  fireEvent.click(screen.getByText('已信任设备 · 管理与诊断'))
  fireEvent.click(screen.getByRole('button',{name:'取消设备信任'}))
  await screen.findByText(/尚未配对可信设备/)
})

it('requires only the full fingerprint check on first pairing',async()=>{
  const {calls}=mount(false)
  const allow=await screen.findByRole('button',{name:'允许'})
  expect(allow).toBeDisabled()
  expect(screen.getByText(fingerprint)).toBeVisible()
  expect(screen.getAllByRole('checkbox')).toHaveLength(1)
  fireEvent.click(screen.getByRole('checkbox',{name:/我已核对完整指纹/}))
  expect(allow).toBeEnabled()
  fireEvent.click(allow)
  await screen.findByText('日常管理已授权')
  expect(calls.find(c=>c.action==='allow')).toEqual({action:'allow',pending:'request-one',fingerprint,preview})
})

it('denies an untrusted request without pairing, and preserves prior grant on denial',async()=>{
  const {calls,client,getState,setState}=mount(false)
  await screen.findByRole('button',{name:'拒绝'})
  const state=getState()
  setState({...state,grant:{id:'previous',end:0,remaining:4,projects:[],accounts:[],tests:[]}})
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  fireEvent.click(screen.getByRole('button',{name:'拒绝'}))
  await screen.findByText('已拒绝本次申请')
  expect(screen.getByText('日常管理已授权')).toBeInTheDocument()
  expect(calls.filter(c=>c.action!=='status')).toEqual([{action:'deny',pending:'request-one',fingerprint,preview}])
})

it('never widens a displayed proposal on inventory refresh or changed preview',async()=>{
  const {calls,client,getState,setState}=mount(true)
  const allow=await screen.findByRole('button',{name:'允许'})
  const state=getState()
  setState({...state,inventory:{...inventory,projects:[...inventory.projects,{id:5,name:'新增项目',path:'C:/Private/new',testAvailable:false}]}})
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  expect(allow).toBeEnabled()
  expect(screen.queryByText('新增项目')).not.toBeInTheDocument()
  setState({...state,pending:{...state.pending!,preview:'c'.repeat(64)}})
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  await waitFor(()=>expect(allow).toBeDisabled())
  expect(screen.getByRole('alert')).toHaveTextContent('授权范围已变化')
  expect(calls.some(c=>c.action==='allow')).toBe(false)
})

it('fails closed if a legacy or incomplete request has no explicit proposal',async()=>{
  const {calls}=mount(true,false,false)
  expect(await screen.findByRole('button',{name:'允许'})).toBeDisabled()
  expect(screen.getByRole('alert')).toHaveTextContent('申请缺少完整权限清单')
  expect(screen.queryByText('仅库存项目')).not.toBeInTheDocument()
  expect(calls.some(c=>c.action==='allow')).toBe(false)
})

it('surfaces a backend refusal instead of silently falling back or showing authorization',async()=>{
  const {calls}=mount(true,true)
  fireEvent.click(await screen.findByRole('button',{name:'允许'}))
  expect(await screen.findByRole('alert')).toHaveTextContent('授权范围已失效')
  expect(screen.queryByText('日常管理已授权')).not.toBeInTheDocument()
  expect(calls.filter(c=>c.action==='allow')).toHaveLength(1)
  expect(screen.getByRole('button',{name:'允许'})).toBeDisabled()
})

it('rejects a stale scope while preserving the exact deny action',async()=>{
  const {calls,client,getState,setState}=mount(true)
  const allow=await screen.findByRole('button',{name:'允许'})
  const state=getState()
  setState({...state,pending:{...state.pending!,stale:true}})
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  await waitFor(()=>expect(allow).toBeDisabled())
  expect(screen.getByRole('button',{name:'拒绝'})).toBeEnabled()
  fireEvent.click(screen.getByRole('button',{name:'拒绝'}))
  await screen.findByText('已拒绝本次申请')
  expect(calls.filter(c=>c.action!=='status')).toEqual([{action:'deny',pending:'request-one',fingerprint,preview}])
})

it('cannot approve incomplete special maintenance restrictions or a missing initialization team label',async()=>{
  const invalid={...proposal,maintenance:[{...proposal.maintenance[0],manualMerge:false as unknown as true}],initializations:[{...proposal.initializations[0],teamName:''}]}
  const {calls}=mount(true,false,true,invalid)
  expect(await screen.findByRole('button',{name:'允许'})).toBeDisabled()
  expect(screen.getByRole('alert')).toHaveTextContent('申请缺少完整权限清单')
  fireEvent.click(screen.getByRole('button',{name:'拒绝'}))
  await screen.findByText('已拒绝本次申请')
  expect(calls.filter(c=>c.action!=='status')).toEqual([{action:'deny',pending:'request-one',fingerprint,preview}])
})
