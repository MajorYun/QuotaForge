import { Bot, Code2, Compass, FlaskConical, Palette, Rocket, ShieldCheck, type LucideIcon } from 'lucide-react'
import clsx from 'clsx'

const MAP: Record<string, { icon: LucideIcon; tone: string }> = {
  architect: { icon: Compass, tone: 'text-info' },
  art_director: { icon: Palette, tone: 'text-violet' },
  developer: { icon: Code2, tone: 'text-accent-strong' },
  qa: { icon: FlaskConical, tone: 'text-success' },
  reviewer: { icon: ShieldCheck, tone: 'text-warn' },
  release_engineer: { icon: Rocket, tone: 'text-mock' },
  custom: { icon: Bot, tone: 'text-text-muted' },
}

export function RoleGlyph({ roleKey, size = 16, framed = false, className }: { roleKey?: string | null; size?: number; framed?: boolean; className?: string }) {
  const entry = MAP[roleKey || 'custom'] || MAP.custom
  const Icon = entry.icon
  if (!framed) return <Icon size={size} className={clsx(entry.tone, className)} strokeWidth={1.85} />
  return (
    <span
      className={clsx(
        'inline-flex shrink-0 items-center justify-center rounded-[6px] border border-border bg-bg-elev2',
        size >= 16 ? 'h-7 w-7' : 'h-6 w-6',
        className,
      )}
    >
      <Icon size={size} className={entry.tone} strokeWidth={1.85} />
    </span>
  )
}
