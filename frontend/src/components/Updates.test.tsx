import { render, screen, fireEvent } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { invoke } from '@tauri-apps/api/core'
import { Updates } from './Updates'

vi.mock('../lib/desktop', () => ({ isDesktop: true }))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('@tauri-apps/api/event', () => ({ listen: async () => () => {} }))

it('checks the selected channel, displays notes and only sends the confirmed offer', async () => {
  const offer = { version: '1.1.0-rc.3', notes: '修复调度', sha256: 'f'.repeat(64) }
  const call = vi.mocked(invoke).mockResolvedValueOnce(true).mockResolvedValueOnce(offer)
    .mockRejectedValueOnce('仍有任务运行')
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
  render(<Updates version="1.1.0-rc.2" />)
  fireEvent.click(await screen.findByLabelText('包含预发布版本'))
  fireEvent.click(screen.getByText('检查更新'))
  await screen.findByText(offer.notes)
  expect(call).toHaveBeenLastCalledWith('check_update', { preview: true, install: null })
  const button = screen.getByText('下载并安装 v' + offer.version)
  fireEvent.click(button)
  expect(call).toHaveBeenCalledTimes(2)
  fireEvent.click(button)
  expect(call).toHaveBeenLastCalledWith('check_update', { preview: true, install: offer })
  await screen.findByText('仍有任务运行')
  confirm.mockRestore()
  localStorage.removeItem('qf.preview')
})
