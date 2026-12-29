export const isDesktop = typeof window !== 'undefined' && ('__TAURI_INTERNALS__' in window || '__TAURI__' in window)

export function desktopLabel(): string {
  return isDesktop ? 'QuotaForge Desktop' : 'Web 预览'
}

export async function pickDirectory(): Promise<string | null> {
  if (!isDesktop) return null
  try {
    const { open } = await import('@tauri-apps/plugin-dialog')
    const selected = await open({ directory: true, multiple: false, title: '选择本地文件夹' })
    return typeof selected === 'string' ? selected : null
  } catch {
    return null
  }
}

export async function pickFiles(): Promise<string[]> {
  if (!isDesktop) return []
  try {
    const { open } = await import('@tauri-apps/plugin-dialog')
    const selected = await open({ directory: false, multiple: true, title: '选择附件' })
    if (!selected) return []
    return Array.isArray(selected) ? selected : [selected]
  } catch {
    return []
  }
}

export async function revealPath(path: string): Promise<boolean> {
  if (!isDesktop) return false
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('reveal_path', { path })
    return true
  } catch {
    return false
  }
}
