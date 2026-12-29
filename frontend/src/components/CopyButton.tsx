import { useState } from 'react'
import { Check, Copy } from 'lucide-react'
import clsx from 'clsx'

export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    /* fall through to legacy path */
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch {
    return false
  }
}

export function CopyButton({
  text,
  label,
  className,
  iconOnly = false,
  onResult,
}: {
  text: string
  label?: string
  className?: string
  iconOnly?: boolean
  onResult?: (ok: boolean) => void
}) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className={clsx(iconOnly ? 'btn btn-icon' : 'btn btn-sm', className)}
      aria-label={label || '复制'}
      title={label || '复制'}
      onClick={async (event) => {
        event.stopPropagation()
        const ok = await copyText(text)
        onResult?.(ok)
        if (ok) {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 1400)
        }
      }}
    >
      {copied ? <Check size={13} className="text-success" /> : <Copy size={13} />}
      {!iconOnly && <span>{copied ? '已复制' : label || '复制'}</span>}
    </button>
  )
}
