import { describe, expect, it } from 'vitest'
import {
  basename,
  dirname,
  formatAmount,
  formatBytes,
  formatDuration,
  formatQuotaRemaining,
  isImageArtifact,
  isTextArtifact,
  middleTruncate,
  quotaSourceLabel,
  shortSha,
  unitShort,
} from './format'

describe('format helpers', () => {
  it('formats byte sizes at each magnitude', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1536)).toBe('1.5 KB')
    expect(formatBytes(11 * 1024)).toBe('11 KB')
    expect(formatBytes(2.5 * 1024 * 1024)).toBe('2.5 MB')
    expect(formatBytes(null)).toBe('—')
  })

  it('never turns an unknown quota into zero', () => {
    expect(formatQuotaRemaining(null, 'credits')).toBe('未知')
    expect(formatQuotaRemaining(undefined, 'usd')).toBe('未知')
    expect(formatQuotaRemaining(0, 'credits')).toBe('0')
    expect(formatQuotaRemaining(12.5, 'usd')).toBe('$12.50')
  })

  it('formats different units without mixing them', () => {
    expect(formatAmount(1.5, 'credits')).toBe('1.5 credits')
    expect(formatAmount(0.0123, 'usd')).toBe('$0.0123')
    expect(formatAmount(1234, 'requests')).toBe('1,234 次')
    expect(formatAmount(null, 'credits')).toBe('未知')
    expect(unitShort('tokens')).toBe('tokens')
  })

  it('formats durations from ISO timestamps', () => {
    expect(formatDuration('2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')).toBe('<1 秒')
    expect(formatDuration('2026-01-01T00:00:00Z', '2026-01-01T00:01:05Z')).toBe('1 分 5 秒')
    expect(formatDuration(null)).toBe('—')
  })

  it('classifies previewable artifacts by extension and content type', () => {
    expect(isTextArtifact('src/main.py')).toBe(true)
    expect(isTextArtifact('docs/design.md')).toBe(true)
    expect(isTextArtifact('assets/logo.png')).toBe(false)
    expect(isImageArtifact('assets/logo.png')).toBe(true)
    expect(isImageArtifact('file.bin', 'image/webp')).toBe(true)
    expect(isImageArtifact('src/main.py', 'text/x-python')).toBe(false)
  })

  it('handles paths, short hashes and source labels', () => {
    expect(basename('docs\\nested\\design.md')).toBe('design.md')
    expect(dirname('docs/nested/design.md')).toBe('docs/nested')
    expect(shortSha('abcdef1234567890')).toBe('abcdef12')
    expect(shortSha(null)).toBe('—')
    expect(quotaSourceLabel('simulated')).toBe('模拟数据')
    expect(quotaSourceLabel('provider_reported')).toBe('平台返回')
    expect(middleTruncate('C:/Users/example/very/long/path/to/project', 24)).toContain('…')
  })
})
