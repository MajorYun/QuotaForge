import { useState, useRef, useEffect } from 'react'
import { isDesktopSession } from '../../lib/desktopSession'
import { CeoRoutinePanel, useRoutineStatus } from './CeoRoutinePanel'

export function DotPanel() {
  const dialog = useRef<HTMLDialogElement>(null)
  const [opened, setOpened] = useState(false)
  const routine = useRoutineStatus()
  const seenPending = useRef<string>()
  useEffect(()=>{
    const pending = routine.data?.pending
    if (routine.isError || !pending || pending.expires*1000<=Date.now() || seenPending.current===pending.id) return
    seenPending.current = pending.id
    if(dialog.current && !dialog.current.open){setOpened(true);dialog.current.showModal()}
  },[routine.data?.pending,routine.isError])
  if (!isDesktopSession) return null
  return <>
    <button className="btn" onClick={()=>{setOpened(true);dialog.current?.showModal();void routine.refetch()}}>
      奶龙授权{!routine.isError && routine.data?.pending && <span className="ml-1 rounded bg-accent-soft px-1.5 py-0.5 text-xs font-semibold text-accent">待确认</span>}
    </button>
    <dialog aria-label="奶龙授权" style={{maxHeight:'85dvh',maxWidth:'94vw',overflowY:'auto',overflowWrap:'anywhere'}} ref={dialog} onClose={()=>setOpened(false)} className="m-auto w-[620px] max-h-[80vh] overflow-auto rounded-xl border border-border bg-bg p-5 text-sm text-text shadow-xl backdrop:bg-black/40">
      <h2 className="text-base font-semibold">奶龙授权</h2>
      {opened && <CeoRoutinePanel status={routine}/>}
      <div className="mt-4 flex justify-end"><button className="btn" onClick={()=>dialog.current?.close()}>关闭</button></div>
    </dialog>
  </>
}
