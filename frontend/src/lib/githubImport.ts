/**
 * Pure helpers for the GitHub import UI (P1-06).
 */

/** Deterministic idempotency key for one import attempt (same params -> same key). */
export function makeImportIdempotencyKey(parts: Array<string | number | null | undefined>): string {
  const text = parts.map((part) => (part === null || part === undefined ? '' : String(part))).join('|')
  let h1 = 0x811c9dc5
  let h2 = 0x01000193
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i)
    h1 = Math.imul(h1 ^ code, 0x01000193) >>> 0
    h2 = Math.imul(h2 + code, 0x85ebca6b) >>> 0
  }
  return `gh-${h1.toString(16).padStart(8, '0')}${h2.toString(16).padStart(8, '0')}`
}

export function visibilityLabel(visibility: string): string {
  if (visibility === 'private') return '私有'
  if (visibility === 'internal') return '内部'
  if (visibility === 'public') return '公开'
  return visibility || '未知'
}

/** Short, user-facing GitHub error hints mapped from backend error codes. */
export function githubErrorHint(code?: string): string {
  switch (code) {
    case 'github_not_connected':
      return '请先在「能力中心 → 插件 / 连接器」完成 GitHub 授权。'
    case 'github_unauthorized':
      return 'GitHub 授权已失效，请重新授权后再试。'
    case 'github_sso_required':
      return '该组织要求 SAML SSO 授权，请先在 GitHub 完成组织 SSO 授权。'
    case 'github_rate_limited':
      return 'GitHub 接口限流，请稍后重试（未显示完整列表）。'
    case 'github_forbidden':
      return '当前授权无权访问该资源，可能需要组织批准或更大的 scope。'
    case 'github_unreachable':
    case 'github_upstream_error':
      return '无法连接 GitHub，请检查网络后重试。'
    case 'github_target_not_empty':
    case 'github_target_conflict':
      return '目标文件夹不可覆盖，请换一个空目录或不存在的路径。'
    case 'github_ref_not_found':
      return '所选分支在远端不存在，请检查分支名。'
    case 'github_import_conflict':
      return '相同的幂等键对应了不同的导入参数，请重新选择后重试。'
    default:
      return ''
  }
}
