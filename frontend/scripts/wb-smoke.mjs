/**
 * Runtime smoke probe for the phase-2 surfaces (workbench shell, quota center, extensions, delivery).
 * Drives a real browser against a running stack and prints console/page errors.
 *
 * Usage:
 *   QF_BASE=http://127.0.0.1:5175 QF_API=http://127.0.0.1:8877 node scripts/wb-smoke.mjs
 * Writes screenshots to QF_OUT (default ../.tmp/wb-shots).
 */
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.QF_BASE || 'http://127.0.0.1:5175'
const api = process.env.QF_API || 'http://127.0.0.1:8877'
const outDir = process.env.QF_OUT || path.resolve(process.cwd(), '..', '.tmp', 'wb-shots')
const theme = process.env.QF_THEME || 'dark'
fs.mkdirSync(outDir, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const errors = []
const notes = []

const context = await browser.newContext({ viewport: { width: 1600, height: 980 }, locale: 'zh-CN' })
await context.addInitScript((t) => {
  try {
    localStorage.setItem('qf.theme', t)
    localStorage.setItem('qf.sidebar', 'open')
    localStorage.setItem('qf.inspector', 'open')
  } catch (e) {}
}, theme)
const page = await context.newPage()
page.on('console', (msg) => {
  if (msg.type() === 'error') errors.push(`[console] ${msg.text().slice(0, 300)}`)
})
page.on('pageerror', (err) => errors.push(`[pageerror] ${err.message.slice(0, 300)}`))
page.on('requestfailed', (req) => {
  const u = req.url()
  if (u.startsWith(base) || u.startsWith(api)) errors.push(`[requestfailed] ${req.method()} ${u} :: ${req.failure()?.errorText}`)
})

const shot = async (name) => {
  await page.screenshot({ path: path.join(outDir, `${theme}-${name}.png`) })
  console.log('shot', name)
}

async function goto(route, wait = 1200) {
  await page.goto(base + route, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(wait)
}

// --- Select the seeded project first so every panel has real data ---
let projectName = null
try {
  const list = await (await fetch(`${api}/api/projects`)).json()
  projectName = list.projects?.[0]?.name ?? null
} catch (err) {
  notes.push(`could not read projects from API: ${err.message}`)
}
if (projectName) {
  await goto('/workbench', 1200)
  await page.getByTestId('left-workbench').getByRole('button', { name: /选择项目|切换到其他项目|项目/ }).first().click().catch(() => {})
  await page.waitForTimeout(300)
  const picked = page.getByText(projectName, { exact: true }).first()
  if (await picked.count()) {
    await picked.click()
    await page.waitForTimeout(900)
    notes.push(`selected project via dropdown: ${projectName}`)
  } else {
    notes.push(`project dropdown item not found for ${projectName}`)
  }
}

// --- Quota center: every tab + refresh ---
for (const [key, label] of [
  ['overview', '总览'],
  ['accounts', '账户与额度'],
  ['platforms', '平台能力'],
  ['trend', '历史趋势'],
  ['records', '明细'],
  ['snapshots', '快照'],
]) {
  await goto('/quota')
  await page.getByRole('button', { name: label, exact: true }).click()
  await page.waitForTimeout(700)
  if (key === 'trend') {
    const bars = await page.locator('[aria-label="按天趋势柱状图"] [style*="height"]').count()
    const st = await page.locator('[aria-label="按天趋势柱状图"] [style*="height"]').last().evaluate((el) => {
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      return { height: cs.height, width: r.width, bg: cs.backgroundColor, cls: el.className }
    }).catch(() => null)
    console.log('trend bars:', bars, JSON.stringify(st))
  }
  await shot(`quota-${key}`)
}

// --- Workbench shell ---
await goto('/workbench', 1800)
const shellVisible = await page.getByTestId('workbench-shell').isVisible().catch(() => false)
console.log('workbench shell visible:', shellVisible)
if (!shellVisible) errors.push('workbench-shell not visible')
await shot('workbench-left-tabs')
const tabsVisible = await page.getByTestId('workbench-tabs').isVisible().catch(() => false)
const rightVisible = await page.getByTestId('right-panel').isVisible().catch(() => false)
console.log('tabs:', tabsVisible, 'right panel:', rightVisible)
if (!tabsVisible) errors.push('workbench-tabs not visible')

// right panel tabs
for (const [key, label] of [
  ['team', 'AI 团队'],
  ['plan', '执行计划'],
  ['changes', '代码变更'],
  ['review', '审查结果'],
]) {
  const btn = page.getByTestId('right-panel').locator(`[role="tab"][title="${label}"]`).first()
  if (await btn.count()) {
    await btn.click()
    await page.waitForTimeout(600)
    await shot(`workbench-right-${key}`)
    if (key === 'changes') {
      const right = page.getByTestId('right-panel')
      const modeBtn = right.getByRole('button', { name: '工作区', exact: true }).first()
      if (await modeBtn.count()) {
        await modeBtn.click()
        await page.waitForTimeout(1500)
        if ((await page.getByTestId('right-panel').count()) === 0) notes.push('right panel crashed after switching to worktree mode')
        else {
          const rightText = await right.innerText()
          if (!rightText.includes('只读') && !rightText.includes('提交') && !rightText.includes('PR')) notes.push('worktree mode is missing the read-only note about Git write ops')
          const diffFile = right.locator('button', { hasText: /\.(py|ts|md|json)/ }).first()
          if (await diffFile.count()) {
            await diffFile.click()
            await page.waitForTimeout(1200)
            await shot('workbench-right-changes-worktree')
          }
        }
      }
    }
  } else {
    notes.push(`right panel tab not found: ${label}`)
  }
}

// Monaco: double-click a non-markdown artifact in the left file tree -> editor tab opens
try {
  const left = page.getByTestId('left-workbench')
  const codeFile = left.locator('button', { hasText: /\.(py|ts|js|txt)$/ }).first()
  if (await codeFile.count()) {
    await codeFile.dblclick()
    await page.waitForTimeout(2600)
    const hasMonaco = await page.locator('.monaco-editor').count()
    console.log('monaco editors rendered:', hasMonaco)
    if (!hasMonaco) notes.push('monaco editor did not render after opening a code artifact')
    await shot('workbench-monaco')
    // Monaco find widget
    await page.locator('.monaco-editor').first().click()
    await page.keyboard.press('Control+f')
    await page.waitForTimeout(500)
    const findVisible = await page.locator('.find-widget').count()
    if (!findVisible) notes.push('monaco find widget did not open on Ctrl+F')
    await shot('workbench-monaco-find')
    await page.keyboard.press('Escape')

    // project-wide file search inside the editor's search bar
    const openSearch = page.getByRole('button', { name: '打开文件内搜索' }).first()
    if (await openSearch.count()) {
      await openSearch.click()
      await page.waitForTimeout(300)
    }
    const q = page.locator('input[placeholder*="在当前文件中查找"]').first()
    if (await q.count()) {
      console.log('search input found', JSON.stringify(await q.getAttribute('placeholder')))
      await q.fill('describe')
      await q.press('Enter')
      await page.waitForTimeout(1500)
      const hits = await page.locator('button', { hasText: /module_\d+\.py.*:\d+/ }).count()
      console.log('file search hits:', hits)
      if (hits === 0) notes.push('project file search returned no hits for describe')
      await shot('workbench-monaco-filesearch')
    } else notes.push('file search input not found')
  } else notes.push('no code artifact button found in file tree')
} catch (err) {
  notes.push(`monaco probe failed: ${err.message}`)
}

// bottom panel tabs (terminal + logs + tests)
for (const [key, label] of [
  ['terminal', '终端'],
  ['logs', '运行日志'],
  ['tests', '测试结果'],
  ['diagnostics', '错误诊断'],
]) {
  const btn = page.getByTestId('bottom-panel').getByRole('button', { name: new RegExp('^' + label) }).first()
  if (await btn.count()) {
    await btn.click()
    await page.waitForTimeout(900)
    await shot(`workbench-bottom-${key}`)
  } else {
    notes.push(`bottom panel tab not found: ${label}`)
  }
}

// terminal handshake: type `echo` and expect real output from the backend PTY
try {
  const termBtn = page.getByTestId('bottom-panel').getByRole('button', { name: /^终端/ }).first()
  if (await termBtn.count()) {
    await termBtn.click()
    await page.waitForTimeout(1200)
    await page.locator('.xterm').first().click()
    await page.keyboard.type('echo qf-terminal-$((1+1))')
    await page.keyboard.press('Enter')
    await page.waitForTimeout(1500)
    const text = await page.locator('.xterm-rows').first().innerText().catch(() => '')
    console.log('terminal rows sample:', JSON.stringify(text.slice(-240)))
    if (!text.includes('qf-terminal-2')) notes.push('terminal echo output not observed in xterm rows')
    await shot('workbench-terminal-echo')

    // guarded command: real POST /api/projects/{id}/commands/run inside the tests tab
    const testsBtn = page.getByTestId('bottom-panel').getByRole('button', { name: /^测试结果/ }).first()
    if (await testsBtn.count()) {
      await testsBtn.click()
      await page.waitForTimeout(300)
      const input = page.getByTestId('bottom-panel').locator('input').first()
      if (await input.count()) {
        await input.fill('python -c "print(40+2)"')
        const firstRun = page.getByTestId('bottom-panel').getByRole('button', { name: /^运行$/ }).first()
        if (await firstRun.count()) {
          await firstRun.click()
          await page.waitForTimeout(1800)
          const body = await page.getByTestId('bottom-panel').innerText()
          if (!body.includes('42')) notes.push('guarded command did not show output 42')
          else console.log('guarded command ran and showed 42')
          await shot('workbench-tests-run')
        } else notes.push('run button not found in tests tab')
      } else notes.push('tests tab input not found')
    }
    // new-conversation flow: click the + button to open an Agent chat tab, then send a task
    const newChat = page.getByTestId('workbench-tabs').getByRole('button', { name: '新建 Agent 对话' }).first()
    if (await newChat.count()) {
      await newChat.click()
      await page.waitForTimeout(800)
      const aiInput = page.getByLabel('消息输入框').first()
      if (await aiInput.count()) {
        await aiInput.click()
        await aiInput.fill('补充一段状态栏设计说明')
      } else notes.push('chat composer input not found after opening a chat tab')
      const sendBtn = page.getByRole('button', { name: '发送' }).first()
      if (await sendBtn.count()) {
        await sendBtn.click()
        await page.waitForTimeout(2500)
        const bodyText = await page.locator('body').innerText()
        if (!bodyText.includes('补充一段状态栏设计说明')) notes.push('new task message not visible in timeline')
        else console.log('new task created from message input')
        await shot('workbench-chat-created')
      } else notes.push('send button not found')
    } else notes.push('new chat button not found')
  } else {
    notes.push('terminal tab button not found')
  }
} catch (err) {
  notes.push(`terminal probe failed: ${err.message}`)
}

// extensions + delivery + sidebar links
await goto('/extensions', 1100)
await shot('extensions')
await goto('/delivery', 1300)
await shot('delivery')

// Ctrl+K command palette should list the new pages
await page.keyboard.press('Control+k')
await page.waitForTimeout(500)
await page.keyboard.type('额度中心')
await page.waitForTimeout(400)
const paletteText = await page.locator('body').innerText()
if (!paletteText.includes('统一额度中心')) notes.push('command palette does not list 统一额度中心')
await page.keyboard.press('Escape')

// classic shell should render the global quota status bar
await goto('/', 1400)
const quotaBar = await page.getByTestId('quota-status-bar').isVisible().catch(() => false)
console.log('quota status bar on dashboard:', quotaBar)
if (!quotaBar) notes.push('quota-status-bar missing on classic dashboard')

await context.close()
await browser.close()

console.log(errors.length ? `ITEMS:\n${errors.join('\n')}` : 'NO_CONSOLE_ERRORS')
if (notes.length) console.log(`NOTES:\n${notes.join('\n')}`)
if (errors.length) process.exitCode = 1
