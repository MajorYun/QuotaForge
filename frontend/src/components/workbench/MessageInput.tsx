import { forwardRef, type KeyboardEvent, type ReactNode } from 'react'
import { ArrowUp, Square } from 'lucide-react'
import clsx from 'clsx'

interface MessageInputProps {
  value: string
  onChange: (value: string) => void
  onSend: () => void
  onStop?: () => void
  busy?: boolean
  disabled?: boolean
  placeholder?: string
  hint?: ReactNode
  className?: string
  rows?: number
}

/**
 * Shared chat composer: Ctrl+Enter / Enter sends, Shift+Enter newline, Esc clears focus.
 * Used by the Agent workbench, the collaboration workbench and the embedded chat tab.
 */
export const MessageInput = forwardRef<HTMLTextAreaElement, MessageInputProps>(function MessageInput(
  { value, onChange, onSend, onStop, busy = false, disabled = false, placeholder, hint, className, rows = 2 },
  ref,
) {
  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      if (value.trim() && !disabled && !busy) onSend()
    } else if (event.key === 'Escape') {
      ;(event.target as HTMLTextAreaElement).blur()
    }
  }

  return (
    <div className={clsx('panel rounded-[10px] p-1.5', className)}>
      <textarea
        ref={ref}
        value={value}
        rows={rows}
        disabled={disabled}
        placeholder={placeholder ?? '输入指令，Enter 发送，Shift+Enter 换行…'}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        className="max-h-[180px] w-full resize-none bg-transparent px-2 py-1.5 text-[12.5px] leading-relaxed text-text placeholder:text-text-faint focus:outline-none disabled:opacity-50"
        aria-label="消息输入框"
      />
      <div className="flex items-center justify-between gap-2 px-1">
        <span className="min-w-0 truncate text-[11px] text-text-faint">{hint ?? ''}</span>
        <div className="flex shrink-0 items-center gap-1.5">
          {busy && onStop && (
            <button type="button" className="btn btn-sm" onClick={onStop} title="停止当前任务">
              <Square size={11} />
              停止
            </button>
          )}
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={disabled || busy || !value.trim()}
            onClick={onSend}
            title="发送（Enter）"
          >
            <ArrowUp size={12} />
            发送
          </button>
        </div>
      </div>
    </div>
  )
})
