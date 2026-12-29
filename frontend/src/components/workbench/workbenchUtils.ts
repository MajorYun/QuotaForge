import type { Role, Task, TaskEvent, Team } from '../../lib/types'

/** Merge incoming task events into a list, de-duplicating by id and keeping chronological order. */
export function mergeTaskEvents(prev: TaskEvent[], incoming: TaskEvent[]): TaskEvent[] {
  if (!incoming.length) return prev
  const map = new Map<number, TaskEvent>()
  for (const event of prev) map.set(event.id, event)
  let changed = false
  for (const event of incoming) {
    if (!map.has(event.id)) {
      map.set(event.id, event)
      changed = true
    }
  }
  if (!changed) return prev
  return Array.from(map.values()).sort((a, b) => a.id - b.id)
}

export function isSystemEvent(type: string): boolean {
  return [
    'task_status',
    'session',
    'log',
    'usage',
    'retry',
    'recovery',
    'scope_violation',
    'merge',
    'merge_conflict',
    'final',
    'approval',
    'approval_request',
  ].includes(type)
}

export function eventText(event: TaskEvent): string {
  const p = event.payload || {}
  return String(p.text ?? p.message ?? p.summary ?? p.detail ?? event.message ?? '')
}

/** Pick the default role for a team: developer first, then first role. */
export function pickDefaultRole(team: Team | null | undefined, task?: Task | null): Role | null {
  const roles = team?.roles ?? []
  if (task?.role_id) {
    const match = roles.find((r) => r.id === task.role_id)
    if (match) return match
  }
  return roles.find((r) => r.template_key === 'developer') ?? roles[0] ?? null
}

export const ROLE_PATHS: Record<string, string[]> = {
  architect: ['docs/'],
  art_director: ['assets/'],
  developer: ['src/'],
  qa: ['tests/'],
  reviewer: ['docs/'],
  release_engineer: ['docs/'],
  custom: ['docs/'],
}

export const ROLE_DELIVERABLES: Record<string, string[]> = {
  architect: ['docs/architecture.md'],
  art_director: ['assets/'],
  developer: ['src/'],
  qa: ['tests/'],
  reviewer: ['docs/review.md'],
  release_engineer: ['docs/release.md'],
  custom: ['docs/'],
}

/** Reconstruct old/new text of one file from a unified diff (used for side-by-side Monaco diff). */
export function splitUnifiedFile(diff: string): { oldText: string; newText: string } | null {
  const lines = diff.replace(/\r\n/g, '\n').split('\n')
  const oldLines: string[] = []
  const newLines: string[] = []
  let inBody = false
  for (const raw of lines) {
    if (raw.startsWith('@@')) {
      inBody = true
      continue
    }
    if (!inBody) continue
    if (raw.startsWith('diff --git ') || raw.startsWith('index ') || raw.startsWith('+++ ') || raw.startsWith('--- ')) continue
    if (raw.startsWith('new file mode') || raw.startsWith('deleted file mode') || raw.startsWith('similarity index') || raw.startsWith('rename ') || raw.startsWith('old mode') || raw.startsWith('new mode')) continue
    if (raw.startsWith('\\')) continue
    if (raw.startsWith('+')) newLines.push(raw.slice(1))
    else if (raw.startsWith('-')) oldLines.push(raw.slice(1))
    else if (raw.startsWith(' ')) {
      oldLines.push(raw.slice(1))
      newLines.push(raw.slice(1))
    } else if (raw === '') {
      /* trailing empty line from split */
    }
  }
  if (!inBody && oldLines.length === 0 && newLines.length === 0) return null
  return { oldText: oldLines.join('\n'), newText: newLines.join('\n') }
}

/** Normalise a backend "not supported" reason so the UI states plainly that the action is unavailable. */
export function unsupportedReason(what: string): string {
  return `后端尚未提供「${what}」接口，前端不提供伪造操作。`
}
