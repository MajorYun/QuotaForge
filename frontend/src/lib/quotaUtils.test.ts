import { describe, expect, it } from 'vitest'
import {
  blockIsUsable,
  countdownExpired,
  countdownTo,
  creditBlocks,
  findCodexWindows,
  formatPercent,
  pickCodexAccount,
  pickWorkbuddyAccount,
  sourceStateLabel,
  sourceStateTone,
  windowKindLabel,
  windowRemainingPercent,
} from './quotaUtils'
import type { QuotaBlock, QuotaCenterAccount, QuotaWindow } from './types'

const baseWindow: QuotaWindow = {
  key: '5h',
  label: '5 小时窗口',
  kind: 'primary',
  window_minutes: 300,
  supported: true,
  reported: false,
  remaining_percent: null,
  used_percent: null,
  resets_at: null,
  source_state: 'official',
}

function makeAccount(over: Partial<QuotaCenterAccount> = {}): QuotaCenterAccount {
  return {
    account_id: 1,
    label: 'Codex',
    provider_id: 1,
    provider_name: 'Codex',
    provider_kind: 'codex',
    is_mock: false,
    status: 'success',
    status_detail: '',
    windows: [],
    blocks: [],
    unit: 'credits',
    limit: null,
    used: null,
    remaining: null,
    source_state: 'official',
    source_detail: '',
    last_sync_at: null,
    last_sync_error: null,
    unknown: false,
    low: false,
    expiring: false,
    expiring_blocks: [],
    next_reset_at: null,
    next_expiry_at: null,
    get_usage_supported: true,
    features: {},
    note: '',
    records_30d: 0,
    models: [],
    ...over,
  } as QuotaCenterAccount
}

function makeBlock(over: Partial<QuotaBlock> = {}): QuotaBlock {
  return {
    block_key: 'credits',
    label: '积分',
    kind: 'credits',
    unit: 'credits',
    limit: 100,
    used: 20,
    remaining: 80,
    remaining_percent: 80,
    window_minutes: null,
    resets_at: null,
    expires_at: null,
    source_state: 'official',
    is_estimated: false,
    ...over,
  } as QuotaBlock
}

describe('quota source states', () => {
  it('labels every known source state and preserves unknown ones', () => {
    expect(sourceStateLabel('official')).toBe('官方')
    expect(sourceStateLabel('estimated')).toBe('估算')
    expect(sourceStateLabel('cached')).toBe('缓存')
    expect(sourceStateLabel('simulated')).toBe('模拟')
    expect(sourceStateLabel('unknown')).toBe('未知')
    expect(sourceStateLabel('unsupported')).toBe('不支持')
    expect(sourceStateLabel('made_up')).toBe('made_up')
    expect(sourceStateTone('official')).toBe('success')
    expect(sourceStateTone('simulated')).toBe('mock')
    expect(sourceStateTone('nope')).toBe('neutral')
  })
})

describe('window calculations', () => {
  it('prefers reported remaining percent, falls back to used percent, else null', () => {
    expect(windowRemainingPercent({ ...baseWindow, remaining_percent: 42.5 })).toBe(42.5)
    expect(windowRemainingPercent({ ...baseWindow, used_percent: 30 })).toBe(70)
    expect(windowRemainingPercent({ ...baseWindow, remaining_percent: 140 })).toBe(100)
    expect(windowRemainingPercent({ ...baseWindow, used_percent: -10 })).toBe(100)
    expect(windowRemainingPercent(baseWindow)).toBeNull()
  })

  it('formats percentages without inventing numbers', () => {
    expect(formatPercent(42.55)).toBe('42.6%')
    expect(formatPercent(0)).toBe('0%')
    expect(formatPercent(null)).toBe('—')
    expect(formatPercent(undefined)).toBe('—')
  })

  it('labels window kinds', () => {
    expect(windowKindLabel({ ...baseWindow, kind: 'spend_control' })).toBe('消费控制')
    expect(windowKindLabel({ ...baseWindow, kind: 'primary', window_minutes: 300 })).toBe('短期窗口')
    expect(windowKindLabel({ ...baseWindow, kind: 'primary', window_minutes: 1440 })).toBe('主窗口')
    expect(windowKindLabel({ ...baseWindow, kind: 'secondary' })).toBe('长周期窗口')
  })
})

describe('countdowns', () => {
  const now = new Date('2026-01-10T08:00:00Z')

  it('renders a positive countdown in days/hours/minutes', () => {
    expect(countdownTo('2026-01-12T11:30:00Z', now)).toBe('2 天 3 小时')
    expect(countdownTo('2026-01-10T10:15:00Z', now)).toBe('2 小时 15 分')
    expect(countdownTo('2026-01-10T08:05:00Z', now)).toBe('5 分钟')
    // less than a minute left still shows "1 分钟" rather than 0
    expect(countdownTo('2026-01-10T08:00:20Z', now)).toBe('1 分钟')
  })

  it('returns empty string for past, missing or invalid timestamps', () => {
    expect(countdownTo('2026-01-10T07:59:00Z', now)).toBe('')
    expect(countdownTo(null, now)).toBe('')
    expect(countdownTo(undefined, now)).toBe('')
    expect(countdownTo('not-a-date', now)).toBe('')
  })

  it('detects expiry separately from the display string', () => {
    expect(countdownExpired('2026-01-10T07:59:00Z', now)).toBe(true)
    expect(countdownExpired('2026-01-10T08:00:00Z', now)).toBe(true)
    expect(countdownExpired('2026-01-10T08:01:00Z', now)).toBe(false)
    expect(countdownExpired(null, now)).toBe(false)
  })
})

describe('account and block helpers', () => {
  it('finds the 5h and weekly Codex windows by key first, then by duration', () => {
    const byKeys = findCodexWindows(
      makeAccount({
        windows: [
          { ...baseWindow, key: '5h', remaining_percent: 80 },
          { ...baseWindow, key: 'weekly', kind: 'secondary', window_minutes: 10080, remaining_percent: 60 },
        ],
      }),
    )
    expect(byKeys.fiveHour?.key).toBe('5h')
    expect(byKeys.weekly?.key).toBe('weekly')

    const byDuration = findCodexWindows(
      makeAccount({
        windows: [
          { ...baseWindow, key: 'primary', window_minutes: 180, remaining_percent: 50 },
          { ...baseWindow, key: 'secondary', kind: 'secondary', window_minutes: 10080, remaining_percent: 10 },
        ],
      }),
    )
    expect(byDuration.fiveHour?.window_minutes).toBe(180)
    expect(byDuration.weekly?.window_minutes).toBe(10080)

    // a non-percent "spend control" window is not mistaken for one of the Codex windows
    const none = findCodexWindows(
      makeAccount({ windows: [{ ...baseWindow, key: 'spend', kind: 'spend_control', window_minutes: null, source_state: undefined as never, block_key: undefined }] }),
    )
    expect(none).toEqual({ fiveHour: null, weekly: null })
  })

  it('picks only real (non-mock) Codex and WorkBuddy accounts', () => {
    const accounts = [
      makeAccount({ account_id: 1, provider_kind: 'codex', is_mock: true }),
      makeAccount({ account_id: 2, provider_kind: 'codex', is_mock: false }),
      makeAccount({ account_id: 3, provider_kind: 'workbuddy', is_mock: true }),
      makeAccount({ account_id: 4, provider_kind: 'workbuddy', is_mock: false }),
    ]
    expect(pickCodexAccount(accounts)?.account_id).toBe(2)
    expect(pickWorkbuddyAccount(accounts)?.account_id).toBe(4)
    expect(pickCodexAccount([])).toBeNull()
    expect(pickWorkbuddyAccount([accounts[2]])).toBeNull()
  })

  it('treats a block as usable only when it has a value', () => {
    expect(blockIsUsable(makeBlock())).toBe(true)
    expect(blockIsUsable(makeBlock({ remaining: null, remaining_percent: 10 }))).toBe(true)
    expect(blockIsUsable(makeBlock({ remaining: null, remaining_percent: null }))).toBe(false)
  })

  it('collects only credit-like blocks, never percent windows', () => {
    const b1 = makeBlock({ block_key: 'a', kind: 'credits' })
    const b2 = makeBlock({ block_key: 'b', kind: 'money' })
    const b3 = makeBlock({ block_key: 'c', kind: 'percent_window' })
    const b4 = makeBlock({ block_key: 'd', kind: 'tokens' })
    expect(creditBlocks(makeAccount({ blocks: [b1, b2, b3, b4] })).map((b) => b.block_key)).toEqual(['a', 'b'])
    expect(creditBlocks(makeAccount())).toEqual([])
  })
})
