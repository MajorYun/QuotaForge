export function parseDate(value?: string | null): Date | null {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d
}

export function formatDateTime(value?: string | null): string {
  const d = parseDate(value)
  if (!d) return '—'
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const sameYear = d.getFullYear() === now.getFullYear()
  const date = `${sameYear ? '' : `${d.getFullYear()}-`}${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  return `${date} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function formatTime(value?: string | null): string {
  const d = parseDate(value)
  if (!d) return '—'
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

export function formatClock(value?: string | null): string {
  const d = parseDate(value)
  if (!d) return '—'
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}

export function formatRelative(value?: string | null): string {
  const d = parseDate(value)
  if (!d) return '—'
  const diff = Date.now() - d.getTime()
  const abs = Math.abs(diff)
  const suffix = diff >= 0 ? '前' : '后'
  if (abs < 45_000) return '刚刚'
  if (abs < 3_600_000) return `${Math.round(abs / 60_000)} 分钟${suffix}`
  if (abs < 86_400_000) return `${Math.round(abs / 3_600_000)} 小时${suffix}`
  if (abs < 7 * 86_400_000) return `${Math.round(abs / 86_400_000)} 天${suffix}`
  return formatDateTime(value)
}

export function formatDuration(start?: string | null, end?: string | null): string {
  const a = parseDate(start)
  if (!a) return '—'
  const b = parseDate(end) ?? new Date()
  const ms = Math.max(0, b.getTime() - a.getTime())
  if (ms < 1000) return '<1 秒'
  const sec = Math.floor(ms / 1000)
  if (sec < 60) return `${sec} 秒`
  const min = Math.floor(sec / 60)
  if (min < 60) return `${min} 分 ${sec % 60} 秒`
  const hr = Math.floor(min / 60)
  return `${hr} 小时 ${min % 60} 分`
}

export function formatBytes(bytes?: number | null): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export function formatNumber(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return new Intl.NumberFormat('zh-CN').format(value)
}

export function formatCompact(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 }).format(value)
}

export function formatCost(value?: number | null, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const abs = Math.abs(value)
  const d = abs > 0 && abs < 0.01 ? 4 : digits
  return `$${value.toFixed(d)}`
}

export function unitLabel(unit?: string | null): string {
  const key = (unit || '').toLowerCase()
  if (key === 'usd') return '美元'
  if (key === 'credits') return '积分'
  if (key === 'tokens' || key === 'token') return 'Tokens'
  if (key === 'requests') return '次'
  if (key === 'cny') return '人民币'
  return unit || '单位'
}

export function unitShort(unit?: string | null): string {
  const key = (unit || '').toLowerCase()
  if (key === 'usd') return 'USD'
  if (key === 'credits') return 'credits'
  if (key === 'tokens' || key === 'token') return 'tokens'
  if (key === 'requests') return '次'
  return unit || '—'
}

export function formatAmount(value: number | null | undefined, unit?: string | null, digits?: number): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '未知'
  const key = (unit || '').toLowerCase()
  if (key === 'usd') return `$${value.toFixed(digits ?? 4)}`
  const max = digits ?? (Math.abs(value) >= 100 ? 1 : 2)
  return `${new Intl.NumberFormat('zh-CN', { maximumFractionDigits: max }).format(value)} ${unitShort(unit)}`
}

export function formatQuotaRemaining(value: number | null | undefined, unit?: string | null): string {
  if (value === null || value === undefined) return '未知'
  const key = (unit || '').toLowerCase()
  if (key === 'usd') return `$${Math.max(0, value).toFixed(2)}`
  return formatNumber(Math.max(0, value))
}

export function formatQuotaLimit(value: number | null | undefined, unit?: string | null): string {
  if (value === null || value === undefined) return '未设置上限'
  const key = (unit || '').toLowerCase()
  if (key === 'usd') return `$${value.toFixed(2)}`
  return formatNumber(value)
}

export function quotaSourceLabel(source?: string | null): string {
  switch (source) {
    case 'simulated':
      return '模拟数据'
    case 'manual':
      return '手动补录'
    case 'provider_reported':
      return '平台返回'
    case 'estimated':
      return '估算'
    case 'mixed':
      return '混合来源'
    case 'unknown':
      return '未知'
    default:
      return source || '未知'
  }
}

export function sourceLabel(source?: string | null): string {
  switch (source) {
    case 'simulated':
      return '模拟'
    case 'manual':
      return '手动'
    case 'provider_reported':
      return '平台上报'
    case 'estimated':
      return '估算'
    default:
      return source || '未知'
  }
}

export function artifactKindLabel(kind?: string | null): string {
  switch (kind) {
    case 'code':
      return '代码'
    case 'doc':
      return '文档'
    case 'art':
      return '美术资源'
    case 'test_report':
      return '测试报告'
    default:
      return kind || '成果'
  }
}

export function isTextArtifact(path: string, contentType = ''): boolean {
  if (/^text\//.test(contentType)) return true
  if (/json|xml|javascript|yaml/.test(contentType)) return true
  return /\.(md|markdown|txt|log|py|ts|tsx|js|jsx|json|ya?ml|toml|ini|cfg|css|scss|html|htm|svg|sh|ps1|bat|sql|rs|go|java|kt|c|h|cpp|hpp|cs|rb|php|vue|svelte|csv|tsv|diff|patch)$/i.test(
    path,
  )
}

export function isImageArtifact(path: string, contentType = ''): boolean {
  return /^image\//.test(contentType) || /\.(png|jpe?g|webp|gif|bmp|ico)$/i.test(path)
}

export function shortSha(sha?: string | null): string {
  if (!sha) return '—'
  return sha.slice(0, 8)
}

export function middleTruncate(path: string, max = 48): string {
  if (path.length <= max) return path
  const keep = Math.floor((max - 1) / 2)
  return `${path.slice(0, keep)}…${path.slice(-keep)}`
}

export function basename(path: string): string {
  const parts = path.replace(/\\/g, '/').split('/').filter(Boolean)
  return parts[parts.length - 1] || path
}

export function dirname(path: string): string {
  const norm = path.replace(/\\/g, '/')
  const idx = norm.lastIndexOf('/')
  return idx <= 0 ? '' : norm.slice(0, idx)
}

export function plural(n: number, zh: string, en = ''): string {
  return `${n} ${zh}${en && n !== 1 ? en : ''}`
}

export function clamp(n: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, n))
}
