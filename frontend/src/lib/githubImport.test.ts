import { describe, expect, it } from 'vitest'
import { githubErrorHint, makeImportIdempotencyKey, visibilityLabel } from './githubImport'

describe('githubImport helpers', () => {
  it('builds stable idempotency keys for the same import parameters', () => {
    const a = makeImportIdempotencyKey(['session-1', 555, 'main', 'my-repo', 2])
    const b = makeImportIdempotencyKey(['session-1', 555, 'main', 'my-repo', 2])
    const c = makeImportIdempotencyKey(['session-1', 555, 'dev', 'my-repo', 2])
    expect(a).toBe(b)
    expect(a).not.toBe(c)
    expect(a.startsWith('gh-')).toBe(true)
    expect(a.length).toBeLessThanOrEqual(40)
  })

  it('maps visibility labels without inventing values', () => {
    expect(visibilityLabel('private')).toBe('私有')
    expect(visibilityLabel('internal')).toBe('内部')
    expect(visibilityLabel('public')).toBe('公开')
    expect(visibilityLabel('')).toBe('未知')
  })

  it('maps structured backend error codes to actionable hints', () => {
    expect(githubErrorHint('github_not_connected')).toContain('GitHub 授权')
    expect(githubErrorHint('github_rate_limited')).toContain('限流')
    expect(githubErrorHint('github_sso_required')).toContain('SSO')
    expect(githubErrorHint('unknown-code')).toBe('')
  })
})
