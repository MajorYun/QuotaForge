/**
 * Capture the real UI against a running QuotaForge backend (default http://127.0.0.1:8765, Vite on 5173).
 * Usage: node scripts/shots.mjs
 * Outputs PNGs into ../docs/screenshots.
 */
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.QF_BASE || 'http://127.0.0.1:5173'
const api = process.env.QF_API || 'http://127.0.0.1:8765'
const outDir = path.resolve(process.cwd(), '..', 'docs', 'screenshots')
fs.mkdirSync(outDir, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const errors = []

async function newPage(theme = 'dark', viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: 1, locale: 'zh-CN' })
  await context.addInitScript((t) => {
    try {
      localStorage.setItem('qf.theme', t)
      localStorage.setItem('qf.sidebar', 'open')
      localStorage.setItem('qf.inspector', 'open')
    } catch (e) {}
  }, theme)
  const page = await context.newPage()
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(`[${theme}] ${msg.text().slice(0, 240)}`)
  })
  page.on('pageerror', (err) => errors.push(`[${theme}] PAGEERROR ${err.message}`))
  return { context, page }
}

const shot = async (page, name) => {
  await page.screenshot({ path: path.join(outDir, `${name}.png`) })
  console.log('shot', name)
}

async function goto(page, route, wait = 1100) {
  await page.goto(base + route, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(wait)
}

// ---------------------------------------------------------------------------
// Dark theme gallery
// ---------------------------------------------------------------------------
const { context: darkCtx, page } = await newPage('dark')

for (const [name, route] of [
  ['dashboard', '/'],
  ['projects', '/projects'],
  ['team', '/team'],
  ['providers', '/providers'],
  ['tasks', '/tasks'],
  ['collab', '/collab'],
  ['artifacts', '/artifacts'],
  ['settings', '/settings'],
]) {
  await goto(page, route)
  await shot(page, name)
}

// Task views
await goto(page, '/tasks', 800)
await page.getByRole('button', { name: '看板' }).click()
await page.waitForTimeout(350)
await shot(page, 'tasks-board')
await page.getByRole('button', { name: '依赖图' }).click()
await page.waitForTimeout(350)
await shot(page, 'tasks-dag')

// Team detail views
await goto(page, '/team', 800)
await page.getByRole('button', { name: '角色模板' }).click()
await page.waitForTimeout(350)
await shot(page, 'team-templates')
await page.keyboard.press('Escape')
await page.getByRole('tab', { name: '系统提示词' }).click()
await page.waitForTimeout(250)
await shot(page, 'team-prompt')
await page.getByRole('tab', { name: '版本历史' }).click()
await page.waitForTimeout(700)
await shot(page, 'team-versions')

// Artifact previews: SVG image + code source
await goto(page, '/artifacts', 900)
const tree = page.getByLabel('成果目录树')
if (await tree.getByRole('button', { name: /\.svg/ }).count()) {
  await tree.getByRole('button', { name: /\.svg/ }).first().click()
  await page.waitForTimeout(800)
  await shot(page, 'artifacts-art')
}
if (await tree.getByRole('button', { name: /\.py/ }).count()) {
  await tree.getByRole('button', { name: /\.py/ }).first().click()
  await page.waitForTimeout(700)
  await shot(page, 'artifacts-code')
}

// Usage with a taller viewport so the unit summary and trend chart are both visible
await page.setViewportSize({ width: 1440, height: 1220 })
await goto(page, '/usage', 1000)
await shot(page, 'usage')
await page.setViewportSize({ width: 1440, height: 900 })

// Optional live collaboration capture: create a slow independent task, then catch it mid-run.
if (process.env.QF_SHOTS_LIVE === '1') {
  try {
    const headers = { 'Content-Type': 'application/json' }
    const projects = await (await fetch(`${api}/api/projects`)).json()
    const project = projects.projects[0]
    const providers = await (await fetch(`${api}/api/providers`)).json()
    const mock = providers.providers.find((p) => p.is_mock)
    const oldDelay = mock.config?.step_delay
    await fetch(`${api}/api/providers/${mock.id}`, { method: 'PATCH', headers, body: JSON.stringify({ config: { step_delay: 0.7, scenario: 'normal' } }) })
    const teams = await (await fetch(`${api}/api/teams`)).json()
    const role = teams.teams[0].roles.find((r) => r.template_key === 'developer')
    const stamp = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    const title = `为命令面板补充键盘导航提示 ${stamp}`
    const created = await (await fetch(`${api}/api/projects/${project.id}/tasks`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ title, description: '演示实时事件流：补充键盘导航提示并运行验证。', goal: title, role_id: role.id, allowed_paths: ['src/'], deliverables: ['src/navigation-hints.ts'] }),
    })).json()
    await goto(page, '/collab', 600)
    const taskButton = page.getByLabel('任务树与智能体').locator(`button[title^="T-${created.id} "]`)
    await taskButton.click()
    await page.waitForTimeout(2400)
    await shot(page, 'collab-live')
    await fetch(`${api}/api/providers/${mock.id}`, { method: 'PATCH', headers, body: JSON.stringify({ config: { step_delay: oldDelay ?? 0.06, scenario: 'normal' } }) })
  } catch (err) {
    console.log('live capture skipped:', err.message)
  }
}

await darkCtx.close()

// ---------------------------------------------------------------------------
// Light theme gallery
// ---------------------------------------------------------------------------
const { context: lightCtx, page: light } = await newPage('light')
await goto(light, '/')
await shot(light, 'light-dashboard')
await goto(light, '/tasks', 900)
await shot(light, 'light-tasks')
await goto(light, '/team', 900)
await shot(light, 'light-team')
await goto(light, '/collab', 2400)
await shot(light, 'light-collab')
await goto(light, '/usage', 1100)
await shot(light, 'light-usage')
await goto(light, '/settings', 900)
await shot(light, 'light-settings')
await lightCtx.close()

console.log(errors.length ? `CONSOLE ERRORS:\n${errors.join('\n')}` : 'NO_CONSOLE_ERRORS')
await browser.close()
if (errors.length) process.exitCode = 1
