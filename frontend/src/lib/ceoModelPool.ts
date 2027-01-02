/** Select an exact current account snapshot, never auto-authorize future models. */
export function togglePoolGroup(selected: string[], group: string[], limit = 24): string[] {
  const keys = [...new Set(group)]
  if (keys.every(k => selected.includes(k))) return selected.filter(k => !keys.includes(k))
  const next = [...new Set([...selected, ...keys])]
  return next.length <= limit ? next : selected
}

export function canTogglePoolGroup(selected: string[], group: string[], limit = 24): boolean {
  return group.every(k => selected.includes(k)) || new Set([...selected, ...group]).size <= limit
}
