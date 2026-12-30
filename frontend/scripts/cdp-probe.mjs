/**
 * Internal helper used by scripts/desktop-acceptance.py.
 * Connects to a running QuotaForge desktop window through the WebView2 DevTools port and verifies:
 *  - the production page is loaded from the loopback backend SPA;
 *  - Tauri IPC is available to the remote loopback origin;
 *  - custom commands and the native folder picker actually work from that page.
 */
import { chromium } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const pid = process.argv[2]
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const browser = await chromium.connectOverCDP(process.env.QF_CDP_URL || 'http://127.0.0.1:9222')
const pages = browser.contexts().flatMap((c) => c.pages())
console.log('PAGES', pages.map((p) => p.url()))
const page = pages.find((p) => p.url().startsWith('http://127.0.0.1:8765/'))
if (!page) throw new Error('No WebView page found through DevTools')
console.log('URL', page.url())
console.log('TITLE', await page.title())
console.log('HEADING', await page.locator('h1').first().textContent())
const tauri = await page.evaluate(() => ({
  hasInternals: !!window.__TAURI_INTERNALS__,
  keys: Object.keys(window.__TAURI_INTERNALS__ || {}),
}))
console.log('TAURI', JSON.stringify(tauri))

// Custom Rust command: use a missing path so nothing opens, but we see whether IPC reaches the command.
const reveal = await page.evaluate(async () => {
  try {
    await window.__TAURI_INTERNALS__.invoke('reveal_path', { path: 'Z:\\\\definitely-missing-qf-path' })
    return 'unexpected-ok'
  } catch (e) {
    return 'rejected: ' + String(e)
  }
})
console.log('REVEAL_IPC', reveal)
if (!tauri.hasInternals || !reveal.includes('路径不存在')) throw new Error('Tauri IPC failed')

// Native folder picker: call the dialog plugin, verify the real Win32 dialog appears, then close it.
await page.evaluate(() => {
  window.__dialogProbe = { state: 'pending' }
  window.__TAURI_INTERNALS__.invoke('plugin:dialog|open', {
    options: { directory: true, multiple: false, title: '选择本地文件夹' },
  })
    .then((r) => { window.__dialogProbe = { state: 'resolved', value: r } })
    .catch((e) => { window.__dialogProbe = { state: 'rejected', error: String(e) } })
})
await page.waitForTimeout(1600)
const helper = process.env.QF_DIALOG_HELPER || path.join(repoRoot, 'scripts', 'desktop-dialog-helper.py')
const py = process.env.QF_PYTHON || path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
console.log('DIALOG_WINDOWS', execFileSync(py, [helper, 'close_dialog', pid], { encoding: 'utf8' }).trim())
await page.waitForTimeout(900)
const dialog = await page.evaluate(() => window.__dialogProbe)
console.log('DIALOG_RESULT', JSON.stringify(dialog))
if (dialog.state !== 'resolved') throw new Error('Native dialog failed')
// Disconnect CDP without closing the page or the desktop app.
process.exit(0)
