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
    {id:2,name:'项目乙',path:'C:/Projects/b',testAvailable:false},
  ],
  accounts:[
    {id:3,label:'订阅账号',provider:'Codex',execution:true},
    {id:4,label:'备用账号',provider:'API',execution:false},
  ],
}
function mount(trusted: boolean, reject=false) {
  const pending={id:'request-one',fingerprint,trusted,expires:Math.floor(Date.now()/1000)+180,preview}
  let state:RoutineStatus={target:'127.0.0.1:8765',device:trusted?{fingerprint}:null,pending,grant:null,inventory}
  const calls:Record<string,unknown>[]=[]
  vi.stubGlobal('fetch',vi.fn(async(url:string,init:RequestInit)=>{
    expect(url).toBe('/api/desktop/ceo-v3')
    const req=JSON.parse(init.body as string)
    calls.push(req)
    if (req.action==='allow') {
      if(reject) return new Response(JSON.stringify({error:'授权范围已失效'}),{status:409})
      state={...state,device:{fingerprint},pending:null,grant:{id:'grant',end:0,remaining:req.taskLimit,projects:inventory.projects.filter(p=>req.projects.includes(p.id)),accounts:inventory.accounts.filter(a=>req.accounts.includes(a.id)),tests:req.tests}}
    }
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

it('allows trusted device with one click, all displayed roots and account groups, without per-file or model challenges',async()=>{
  const {calls}=mount(true)
  const allow=await screen.findByRole('button',{name:'允许日常管理与受限开发'})
  expect(allow).toBeEnabled()
  expect(screen.queryByText('首次配对：')).not.toBeInTheDocument()
  fireEvent.click(allow)
  await screen.findByText('日常管理已授权')
  expect(calls.filter(c=>c.action!=='status')).toEqual([{
    action:'allow',pending:'request-one',fingerprint,preview,projects:[1,2],accounts:[3,4],tests:[],minutes:0,taskLimit:6,
  }])
  fireEvent.click(screen.getByRole('button',{name:'立即撤销日常授权'}))
  await screen.findByText(/已信任设备，当前未授权/)
  expect(calls.filter(c=>c.action!=='status').map(c=>c.action)).toEqual(['allow','revoke'])
  vi.spyOn(window,'confirm').mockReturnValueOnce(true)
  fireEvent.click(screen.getByText('已信任设备 · 管理与诊断'))
  fireEvent.click(screen.getByRole('button',{name:'取消设备信任'}))
  await screen.findByText(/尚未配对可信设备/)
})
it('requires fingerprint verification on the first device, supports project exclusion and explicit fixed test opt-in',async()=>{
  const {calls}=mount(false)
  const allow=await screen.findByRole('button',{name:'允许日常管理与受限开发'})
  expect(allow).toBeDisabled()
  expect(screen.getByText(fingerprint)).toBeInTheDocument()
  fireEvent.click(screen.getByText('查看或调整项目根及账号组'))
  fireEvent.click(screen.getByRole('checkbox',{name:/项目乙/}))
  fireEvent.click(screen.getByRole('checkbox',{name:/允许执行该项目已审查并提交/}))
  fireEvent.change(screen.getByLabelText('日常授权时长'),{target:{value:'60'}})
  fireEvent.change(screen.getByLabelText('开发任务上限'),{target:{value:'2'}})
  fireEvent.click(screen.getByRole('checkbox',{name:/我已与可信签名端核对完整指纹/}))
  expect(allow).toBeEnabled()
  fireEvent.click(allow)
  await screen.findByText('日常管理已授权')
  expect(calls.find(c=>c.action==='allow')).toEqual({
    action:'allow',pending:'request-one',fingerprint,preview,projects:[1],accounts:[3,4],tests:[1],minutes:60,taskLimit:2,
  })
})
it('does not widen an already displayed scope on inventory refresh',async()=>{
  const {calls,client,getState,setState}=mount(true)
  const allow=await screen.findByRole('button',{name:'允许日常管理与受限开发'})
  const state=getState()
  setState({...state,pending:{...state.pending!,preview:'c'.repeat(64)},inventory:{...inventory,projects:[...inventory.projects,{id:5,name:'新增项目',path:'C:/Private/new',testAvailable:false}]}})
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  await waitFor(()=>expect(allow).toBeDisabled())
  expect(screen.getByRole('alert')).toHaveTextContent('授权范围已变化')
  expect(calls.some(c=>c.action==='allow')).toBe(false)
})
it('surfaces a backend refusal instead of silently falling back or showing authorization',async()=>{
  const {calls}=mount(true,true)
  fireEvent.click(await screen.findByRole('button',{name:'允许日常管理与受限开发'}))
  expect(await screen.findByRole('alert')).toHaveTextContent('授权范围已失效')
  expect(screen.queryByText('日常管理已授权')).not.toBeInTheDocument()
  expect(calls.filter(c=>c.action==='allow')).toHaveLength(1)
})
