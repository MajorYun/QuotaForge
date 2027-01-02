import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { DotPanel } from './DotPanel'
import { LegacyAuthorizationPanel } from './LegacyAuthorizationPanel'
vi.mock('../../lib/desktopSession',()=>({isDesktopSession:true}))
vi.mock('../../lib/api',()=>({api:{
  projects:async()=>({projects:[{id:1,team_id:3,name:'试验项目',team_name:'开发小队',status:'active'}]}),
  accounts:async()=>({accounts:[{id:7,provider_id:2,provider_kind:'codex',auth_mode:'chatgpt_login',status:'active',label:'订阅账号'}]}),
  providers:async()=>({providers:[{id:2,enabled:true,models:[{id:17,available:true,display_name:'审查模型'}]}]})
}}))
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks()})
it('checks scope before pairing and requires explicit owner confirmation',async()=>{
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','')}})
  const requests:Record<string,unknown>[]=[]
  let active=false
  const challenge={challenge:'a'.repeat(48),target:'127.0.0.1:8765'}
  const proof={public:'a'.repeat(64),fingerprint:'b'.repeat(64),proof:'c'.repeat(128)}
  vi.stubGlobal('fetch',vi.fn(async(url:string,init:RequestInit)=>{
    const request=JSON.parse(init.body as string)
    if(url==='/api/desktop/dot')return new Response(JSON.stringify({active:false}))
    if(url==='/api/desktop/ceo-v3')return new Response(JSON.stringify({target:challenge.target,device:null,pending:null,grant:null,inventory:{projects:[],accounts:[]}}))
    requests.push(request)
    switch(request.action){
      case 'status':return new Response(JSON.stringify(active?{active,target:challenge.target,persistent:true,end:0,project:1,team:3,client:proof.fingerprint,id:'scoped-grant',ops:['roles'],pairs:[[7,17]]}:{active}))
      case 'preflight':return request.ops.includes('execute')?new Response(JSON.stringify({error:'approval_policy 不支持受限审批'}),{status:400}):new Response(JSON.stringify({ready:true,models:[{label:'订阅账号 · 审查模型',execution_error:'仅可查看'}]}))
      case 'challenge':return new Response(JSON.stringify(challenge))
      case 'pair':active=true;return new Response('{}')
      case 'revoke':active=false;return new Response('{}')
      default:throw new Error('unexpected request')
    }
  }))
  const confirm=vi.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><LegacyAuthorizationPanel/></QueryClientProvider>)
  fireEvent.click(screen.getByRole('button',{name:'打开旧版单项目授权（v2）'}))
  expect(await screen.findByRole('option',{name:'试验项目 · 开发小队'})).toBeInTheDocument()
  expect((screen.getByLabelText('授权时长') as HTMLSelectElement).value).toBe('0')
  const issue=screen.getByRole('button',{name:'检查范围并生成配对码'})
  await waitFor(()=>expect(issue).toBeEnabled())
  fireEvent.change(screen.getByLabelText('授予权限'),{target:{value:'execute'}})
  fireEvent.click(await screen.findByLabelText('订阅账号 · 审查模型'))
  fireEvent.click(issue)
  await screen.findByRole('alert')
  expect(requests.find(r=>r.action==='preflight')?.ops).toEqual(expect.arrayContaining(['execute','bind','prompt','team_create']))
  expect(requests.some(r=>r.action==='challenge')).toBe(false)
  expect(screen.getByLabelText('订阅账号 · 审查模型')).toBeChecked()
  fireEvent.change(screen.getByLabelText('授予权限'),{target:{value:'read'}})
  fireEvent.click(issue)
  await screen.findByText(JSON.stringify(challenge))
  fireEvent.change(screen.getByLabelText('配对证明'),{target:{value:JSON.stringify(proof)}})
  fireEvent.click(screen.getByRole('button',{name:'确认配对并授权'}))
  await waitFor(()=>expect(confirm).toHaveBeenCalledTimes(1))
  expect(requests.some(r=>r.action==='pair')).toBe(false)
  await waitFor(()=>expect(screen.getByRole('button',{name:'确认配对并授权'})).toBeEnabled())
  fireEvent.click(screen.getByRole('button',{name:'确认配对并授权'}))
  const revoke=await screen.findByRole('button',{name:'立即撤销授权'})
  expect(requests.find(r=>r.action==='pair')).toEqual(expect.objectContaining({project:1,team:3,minutes:0,persistent:true,pairs:[[7,17]],...proof}))
  fireEvent.click(revoke)
  await screen.findByText('授权已撤销')
})

it('prompts once for a newly signed request and does not require the legacy workflow',async()=>{
  let shown=0
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){shown++;this.setAttribute('open','')}})
  Object.defineProperty(HTMLDialogElement.prototype,'close',{configurable:true,value(){this.removeAttribute('open');this.dispatchEvent(new Event('close'))}})
  const pending={id:'signed-request',fingerprint:'a'.repeat(64),preview:'b'.repeat(64),trusted:true,expires:Math.floor(Date.now()/1000)+180,proposal:{projects:[],accounts:[],tests:[],minutes:60,taskLimit:2,operations:[],budget:[]}}
  vi.stubGlobal('fetch',vi.fn(async(url:string)=>{
    if(url==='/api/desktop/ceo-v3')return new Response(JSON.stringify({target:'127.0.0.1:8765',device:{fingerprint:pending.fingerprint},pending,grant:null,inventory:{projects:[],accounts:[]}}))
    throw new Error('legacy v1/v2 should stay unopened')
  }))
  const client=new QueryClient({defaultOptions:{queries:{retry:false}}})
  render(<QueryClientProvider client={client}><DotPanel/></QueryClientProvider>)
  await screen.findByRole('button',{name:'允许'})
  expect(shown).toBe(1)
  expect(screen.queryByRole('button',{name:'检查范围并生成配对码'})).not.toBeInTheDocument()
  expect(screen.queryByText(/旧版/,{selector:'summary'})).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'关闭'}))
  await client.invalidateQueries({queryKey:['ceo-routine-v3']})
  await waitFor(()=>expect(screen.getByRole('button',{name:/奶龙授权.*待确认/})).toBeInTheDocument())
  expect(shown).toBe(1)
})
