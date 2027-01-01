import { render, screen, fireEvent } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { invoke } from '@tauri-apps/api/core'
import { api } from '../lib/api'
import { Updates } from './Updates'

vi.mock('../lib/desktop', () => ({ isDesktop: true }))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('@tauri-apps/api/event', () => ({ listen: async () => () => {} }))
vi.mock('../lib/api', () => ({
  api: {
    updatesStatus: vi.fn(),
    checkUpdates: vi.fn(),
    confirmUpdate: vi.fn(),
    verifyUpdateInstall: vi.fn(),
  },
  errorMessage: (error: unknown) => (error instanceof Error ? error.message : String(error)),
}))

const offer = {
  version: '1.2.0',
  notes: '修复调度与导入',
  sha256: 'f'.repeat(64),
  url: 'https://github.com/MajorYun/QuotaForge/releases/download/v1.2.0/QuotaForge_1.2.0_x64-setup.exe',
}

function installCapability(overrides: Record<string, unknown> = {}) {
  return {
    supported: false,
    publicKeyConfigured: false,
    installed: false,
    arch: 'x64',
    reason: '此构建未内置更新公钥，仅提供可信 Release 页面',
    releasePage: 'https://github.com/MajorYun/QuotaForge/releases',
    installAllowed: false,
    ...overrides,
  }
}

function checkResult(overrides: Record<string, unknown> = {}) {
  return {
    state: 'available',
    channel: 'stable',
    arch: 'x64',
    currentVersion: '1.1.0-rc.4',
    offer,
    error: null,
    cache: { etag: 'x', checkedAt: '2027-01-01T12:00:00Z', notModified: false, stale: false },
    source: {
      repository: 'MajorYun/QuotaForge',
      manifestUrl: 'https://github.com/MajorYun/QuotaForge/releases/latest/download/latest.json',
    },
    observedAt: '2027-01-01T12:00:00Z',
    install: installCapability({ installAllowed: true, reason: '', supported: true }),
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  vi.mocked(api.updatesStatus).mockResolvedValue({
    state: 'idle',
    channels: ['stable', 'preview'],
    repository: 'MajorYun/QuotaForge',
    releasePage: 'https://github.com/MajorYun/QuotaForge/releases',
    version: '1.1.0-rc.4',
    install: installCapability(),
    cache: {},
  })
  vi.mocked(invoke).mockResolvedValue(true)
})

it('shows release page and reason when the build does not support signed updates', async () => {
  vi.mocked(invoke).mockImplementation(async (cmd: string) => {
    if (cmd === 'update_channel') return false
    return null
  })
  render(<Updates version="1.1.0-rc.4" />)
  await screen.findByText(/此构建未启用签名更新/)
  const link = screen.getByRole('link', { name: '打开可信 Release 页面' })
  expect(link.getAttribute('href')).toBe('https://github.com/MajorYun/QuotaForge/releases')
})

it('checks stable by default, shows notes/source, and only installs after confirm + verify', async () => {
  vi.mocked(api.checkUpdates).mockResolvedValue(checkResult() as never)
  vi.mocked(api.confirmUpdate).mockResolvedValue({
    confirmation: { confirmationId: 'confirm-1', digest: 'd', offer, confirmedAt: '2027-01-01T12:01:00Z' },
    state: 'confirmed',
  })
  vi.mocked(api.verifyUpdateInstall).mockResolvedValue({ allowed: true, message: 'ok' })
  vi.mocked(invoke).mockImplementation(async (cmd: string) => {
    if (cmd === 'update_channel') return true
    if (cmd === 'check_update') return offer
    return null
  })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  render(<Updates version="1.1.0-rc.4" />)
  fireEvent.click(await screen.findByText('检查更新'))
  await screen.findByText('修复调度与导入')
  expect(api.checkUpdates).toHaveBeenCalledWith({ channel: 'stable' })
  expect(screen.getByText(/MajorYun\/QuotaForge\/releases\/latest\/download\/latest\.json/)).toBeTruthy()
  const button = screen.getByText('确认并安装 v1.2.0')
  // First click: user cancels confirmation -> nothing sent to backend/Tauri.
  fireEvent.click(button)
  expect(api.confirmUpdate).not.toHaveBeenCalled()
  // Second click: confirm -> backend confirm + verify -> Tauri install receives the confirmed offer.
  fireEvent.click(button)
  await screen.findByText(/已提交安装 v1.2.0/)
  expect(api.confirmUpdate).toHaveBeenCalledWith({ channel: 'stable', offer })
  expect(api.verifyUpdateInstall).toHaveBeenCalledWith({
    channel: 'stable',
    offer,
    confirmationId: 'confirm-1',
  })
  expect(invoke).toHaveBeenLastCalledWith('check_update', {
    install: { version: '1.2.0', notes: '修复调度与导入', sha256: 'f'.repeat(64) },
    preview: false,
  })
  // Switching channel resets offer and persists the stable/preview selection.
  fireEvent.change(screen.getByLabelText('更新通道'), { target: { value: 'preview' } })
  expect(localStorage.getItem('qf.updateChannel')).toBe('preview')
  expect(screen.queryByText('确认并安装 v1.2.0')).toBeNull()
  confirm.mockRestore()
})

it('explains classified errors with retry time and never offers install when unsupported', async () => {
  vi.mocked(api.checkUpdates).mockResolvedValue(
    checkResult({
      state: 'error',
      offer: null,
      error: { code: 'rate_limited', message: 'GitHub API 配额已用尽（403 限流）', retryAt: '2027-01-01T12:40:00Z' },
      cache: { stale: true, cachedVersion: '1.2.0', checkedAt: '2027-01-01T10:00:00Z' },
      install: installCapability(),
    }) as never,
  )
  render(<Updates version="1.1.0-rc.4" />)
  fireEvent.click(await screen.findByText('检查更新'))
  await screen.findByText(/GitHub API 配额已用尽（403 限流）/)
  expect(screen.getByText(/2027-01-01T12:40:00Z/)).toBeTruthy()
  expect(screen.getByText(/不允许离线安装/)).toBeTruthy()
  expect(screen.getByText(/rate_limited/)).toBeTruthy()
  expect(screen.queryByText(/确认并安装/)).toBeNull()
})

it('blocks install when verification is rejected after confirmation', async () => {
  vi.mocked(api.checkUpdates).mockResolvedValue(checkResult() as never)
  vi.mocked(api.confirmUpdate).mockResolvedValue({
    confirmation: { confirmationId: 'confirm-2', digest: 'd', offer, confirmedAt: '2027-01-01T12:01:00Z' },
    state: 'confirmed',
  })
  vi.mocked(api.verifyUpdateInstall).mockResolvedValue({
    allowed: false,
    code: 'offer_changed',
    message: '报价已变化，请重新检查',
  })
  vi.mocked(invoke).mockImplementation(async (cmd: string) => (cmd === 'update_channel' ? true : null))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  render(<Updates version="1.1.0-rc.4" />)
  fireEvent.click(await screen.findByText('检查更新'))
  fireEvent.click(await screen.findByText('确认并安装 v1.2.0'))
  await screen.findByText('报价已变化，请重新检查')
  expect(invoke).not.toHaveBeenCalledWith('check_update', expect.anything())
  confirm.mockRestore()
})
