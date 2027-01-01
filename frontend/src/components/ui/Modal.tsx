import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import clsx from 'clsx'

interface ModalProps {
  open: boolean
  onClose: () => void
  title: ReactNode
  description?: ReactNode
  children: ReactNode
  footer?: ReactNode
  className?: string
  bodyClassName?: string
  hideClose?: boolean
}

export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  className,
  bodyClassName,
  hideClose = false,
}: ModalProps) {
  const ref = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (!open) {
      if (dialog.open) {
        try {
          dialog.close()
        } catch {
          dialog.removeAttribute('open')
        }
      }
      return
    }
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (!dialog.open) {
      try {
        dialog.showModal()
      } catch {
        dialog.setAttribute('open', '')
      }
    }
    return () => {
      if (dialog.open) {
        try {
          dialog.close()
        } catch {
          dialog.removeAttribute('open')
        }
      }
      if (previous && document.contains(previous)) {
        try {
          previous.focus({ preventScroll: true })
        } catch {
          /* ignore focus restore failures on detached nodes */
        }
      }
    }
  }, [open])

  return (
    <dialog
      ref={ref}
      className={clsx('qf-dialog', className)}
      aria-label={typeof title === 'string' ? title : '对话框'}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target === ref.current) onClose()
      }}
    >
      {open && (
        <div className="flex max-h-[inherit] flex-col">
          <div className="dialog-head">
            <div className="min-w-0">
              <h2 className="text-[14.5px] font-semibold tracking-[-0.01em] text-text">{title}</h2>
              {description && <p className="mt-1 text-[12px] leading-relaxed text-text-muted">{description}</p>}
            </div>
            {!hideClose && (
              <button type="button" className="btn btn-icon -mr-1 -mt-0.5" onClick={onClose} aria-label="关闭对话框">
                <X size={15} />
              </button>
            )}
          </div>
          <div className={clsx('dialog-body', bodyClassName)}>{children}</div>
          {footer && <div className="dialog-foot">{footer}</div>}
        </div>
      )}
    </dialog>
  )
}

interface ConfirmDialogProps {
  open: boolean
  title: string
  description?: ReactNode
  details?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  tone?: 'danger' | 'primary'
  loading?: boolean
  confirmDisabled?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function ConfirmDialog({
  open,
  title,
  description,
  details,
  confirmLabel = '确认',
  cancelLabel = '取消',
  tone = 'primary',
  loading = false,
  confirmDisabled = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  return (
    <Modal
      open={open}
      onClose={loading ? () => undefined : onCancel}
      title={title}
      className="max-w-[440px]"
      hideClose
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onCancel} disabled={loading}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={clsx('btn', tone === 'danger' ? 'btn-danger' : 'btn-primary')}
            onClick={onConfirm}
            disabled={loading || confirmDisabled}
          >
            {loading ? '处理中…' : confirmLabel}
          </button>
        </>
      }
    >
      {description && <p className="text-[12.5px] leading-relaxed text-text-muted">{description}</p>}
      {details && <div className="mt-3">{details}</div>}
    </Modal>
  )
}
