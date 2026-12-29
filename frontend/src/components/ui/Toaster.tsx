import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'

export function Toaster() {
  const { toasts, dismissToast } = useAppState()
  return (
    <div
      className="pointer-events-none fixed bottom-9 right-4 z-[80] flex w-[340px] max-w-[calc(100vw-32px)] flex-col gap-2"
      aria-live="polite"
      aria-atomic="false"
    >
      {toasts.map((toast) => {
        const icon =
          toast.kind === 'success' ? (
            <CheckCircle2 size={15} className="text-success" />
          ) : toast.kind === 'error' ? (
            <XCircle size={15} className="text-danger" />
          ) : toast.kind === 'warning' ? (
            <AlertTriangle size={15} className="text-warn" />
          ) : (
            <Info size={15} className="text-info" />
          )
        return (
          <div
            key={toast.id}
            role={toast.kind === 'error' ? 'alert' : 'status'}
            className={clsx(
              'pointer-events-auto flex animate-rise-in items-start gap-2.5 rounded-[8px] border px-3 py-2.5 shadow-pop',
              'bg-bg-elev2 border-border-strong',
            )}
          >
            <span className="mt-0.5 shrink-0">{icon}</span>
            <div className="min-w-0 flex-1">
              <div className="text-[12.5px] font-medium text-text">{toast.title}</div>
              {toast.description && <div className="mt-0.5 break-words text-[11.5px] leading-relaxed text-text-muted">{toast.description}</div>}
            </div>
            <button
              type="button"
              className="-mr-1 -mt-0.5 rounded p-1 text-text-faint hover:text-text"
              onClick={() => dismissToast(toast.id)}
              aria-label="关闭提示"
            >
              <X size={13} />
            </button>
          </div>
        )
      })}
    </div>
  )
}
