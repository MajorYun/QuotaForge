/**
 * Runtime smoke probe for the phase-3 surfaces (capability centre: experts / skills / plugins / devtools,
 * and the security centre: overview / trusted sources / approval / audit log).
 *
 * Usage:
 *   QF_BASE=http://127.0.0.1:5175 QF_API=http://127.0.0.1:8877 node scripts/cap-smoke.mjs
 * Env: QF_OUT (screenshot dir), QF_THEME (dark|light), QF_SHOTS (1 to write screenshots)
 * Prints console/page errors and exits non-zero when any assertion fails.
 */
import { chromium } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.QF_BASE || 'http://127.0.0.1:5175'
const api = process.env.QF_API || 'http://127.0.0.1:8877'
const outDir = process.env.QF_OUT || path.resolve(process.cwd(), '..', '.tmp', 'cap-shots')
const theme = process.env.QF_THEME || 'dark'
const writeShots = process.env.QF_SHOTS !== '0'
fs.mkdirSync(outDir, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const errors = []
const notes = []
const failed = []
const expect = (cond, message) => {
  if (cond) notes.push(`ok  ${message}`)
  else {
    failed.push(message)
    errors.push(`[assert] ${message}`)
  }
}

const context = await browser.newContext({ viewport: { width: 1600, height: 980 }, locale: 'zh-CN' })
await context.addInitScript((t) => {
  try {
    localStorage.setItem('qf.theme', t)
    localStorage.setItem('qf.sidebar', 'open')
    localStorage.setItem('qf.inspector', 'closed')
  } catch (e) {}
}, theme)
const page = await context.newPage()
page.on('console', (msg) => {
  if (msg.type() === 'error') {
    const text = msg.text()
    // Expected noisy errors are recorded via notes instead of failing the run.
    if (/Failed to load resource.*(401|404|409)/.test(text)) return
    errors.push(`[console] ${text.slice(0, 400)}`)
  }
})
page.on('pageerror', (err) => errors.push(`[pageerror] ${err.message.slice(0, 400)}`))
page.on('requestfailed', (req) => {
  const u = req.url()
  const failure = req.failure()?.errorText ?? ''
  // Route changes cancel in-flight module/chunk fetches (e.g. the Monaco AMD loader), which the
  // browser reports as net::ERR_ABORTED. That is a cancellation, not a failed resource.
  if (failure === 'net::ERR_ABORTED') return
  if (u.startsWith(base) || u.startsWith(api)) errors.push(`[requestfailed] ${req.method()} ${u} :: ${failure}`)
})

const shot = async (name) => {
  if (!writeShots) return
  await page.screenshot({ path: path.join(outDir, `${theme}-${name}.png`) })
  console.log('shot', name)
}
const goto = async (route, wait = 1400) => {
  await page.goto(base + route, { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(wait)
}

// ---------------------------------------------------------------- capability centre
await goto('/capabilities', 1600)
expect(await page.getByRole('heading', { name: /能力中心/ }).count() > 0, 'capabilities page renders the 能力中心 heading')
const tabLabels = await page.locator('[role="tablist"][aria-label="能力中心模块"] [role="tab"]').allTextContents()
expect(tabLabels.length === 4, `capability centre has 4 module tabs (got ${tabLabels.length})`)
await page.waitForTimeout(900)
await shot('capabilities-experts')

// experts: list + prompt editor + domain tab
const expertItems = await page.locator('ul[aria-label] li').count()
expect(expertItems > 0, `expert list has items (${expertItems})`)
const detailTabs = page.locator('[role="tab"]').filter({ hasText: /系统提示词|领域 · 工具/ })
if (await detailTabs.count()) {
  await detailTabs.nth(1).click()
  await page.waitForTimeout(500)
  await shot('capabilities-experts-domain')
  const domainText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
  expect(domainText.includes('后端') && (domainText.includes('强制') || domainText.includes('校验')), 'expert domain tab explains backend-enforced permissions')
  await detailTabs.nth(0).click()
  await page.waitForTimeout(400)
}

// skills tab
await goto('/capabilities?tab=skills', 1700)
await page.waitForTimeout(900)
await shot('capabilities-skills')
const skillText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(skillText.includes('SKILL.md'), 'skills tab mentions SKILL.md')
expect(skillText.includes('托管') || skillText.includes('内置只读'), 'skills tab distinguishes managed and read-only skills')
const installButtons = await page.locator('button:not([disabled])', { hasText: /^安装$/ }).count()
expect(installButtons > 0, 'skills tab now offers an enabled 安装 action (managed skill lifecycle)')
// open the editable scope panel and confirm it exposes the real PUT endpoint UI
const scopeBtn = page.locator('button[aria-expanded]', { hasText: '启用范围' }).first()
if (await scopeBtn.count()) {
  await scopeBtn.click()
  await page.waitForTimeout(700)
  const scopeText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
  expect(scopeText.includes('保存启用范围'), 'scope panel is editable with a save action')
  expect(scopeText.includes('PUT /api/skills/{key}/scope'), 'scope panel references the PUT scope endpoint')
  await shot('capabilities-skills-scope')
} else notes.push('scope button not found (skill selection might be empty)')

// plugins tab
await goto('/capabilities?tab=plugins', 1700)
await page.waitForTimeout(900)
await shot('capabilities-plugins')
const serverItem = page.locator('ul[aria-label="MCP 服务器列表"] li button').first()
const serverCount = await page.locator('ul[aria-label="MCP 服务器列表"] li').count()
expect(serverCount > 0, `MCP server list has items (${serverCount})`)
if (await serverItem.count()) {
  await serverItem.click()
  await page.waitForTimeout(900)
  await shot('capabilities-plugins-detail')
  const body = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
  expect(body.includes('fake-tools') || body.includes('Fake'), 'MCP detail shows the registered server')
  expect(body.includes('可用工具'), 'MCP detail shows the available tools section')
}
// connectors + extension catalog hub: reload fresh without selection, then open the hub tab
await goto('/capabilities?tab=plugins', 900)
const hubBtn = page.getByRole('button', { name: '连接器 · 扩展目录' }).first()
if (await hubBtn.count()) {
  await hubBtn.click()
  await page.waitForTimeout(1200)
  const hubText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
  expect(hubText.includes('连接器（凭据授权'), 'connectors hub lists real connectors')
  expect(hubText.includes('未授权') || hubText.includes('已授权') || hubText.includes('本地可用'), 'connectors show live authorization status')
  expect(hubText.includes('扩展目录（来自可信来源白名单）'), 'extension catalog section is rendered')
  await shot('capabilities-connectors')
} else notes.push('connectors hub toggle not found')
// open register modal (validate required fields) then close
await page.getByRole('button', { name: /^注册$/ }).first().click()
await page.waitForTimeout(400)
await shot('capabilities-plugins-register')
expect(await page.getByText('测试连接（不保存）').count() > 0, 'MCP register modal offers a real test connection')
await page.getByRole('button', { name: /取消|关闭/ }).first().click().catch(() => {})
await page.keyboard.press('Escape')
await page.waitForTimeout(300)

// devtools tab
await goto('/capabilities?tab=devtools', 1700)
await page.waitForTimeout(900)
await shot('capabilities-devtools')
const dtText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(dtText.includes('开发工具能力矩阵'), 'devtools tab shows the capability matrix')
expect(dtText.includes('调试') && dtText.includes('Python pdb'), 'devtools matrix now reports the real Python pdb debug bridge')
expect(dtText.includes('本次调用能力'), 'devtools tab shows task-scoped capability section')
expect(dtText.includes('资源消耗与测试结果'), 'devtools tab shows usage & test results section')

// sidebar navigation
const navLinks = await page.locator('aside[aria-label="主导航"] a').allTextContents()
expect(navLinks.some((t) => t.includes('能力中心')), 'sidebar has 能力中心 nav')
expect(navLinks.some((t) => t.includes('安全中心')), 'sidebar has 安全中心 nav')

// ---------------------------------------------------------------- security centre
await goto('/security', 1800)
await page.waitForTimeout(800)
await shot('security-overview')
let sec = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(sec.includes('安全中心'), 'security page heading')
expect(sec.includes('来源状态总览'), 'security overview stats section')
expect(sec.includes('不以下载量、星标或第三方安全徽章作为可信依据'), 'honesty strip shown verbatim from backend')
expect(sec.includes('不代表安全或已签名'), 'signature honesty statement shown')
expect(sec.includes('扫描通过不等于绝对安全'), 'scan honesty statement shown')
for (const label of ['内置可信', '已审核', '待审核', '已禁用', '风险发现', '来源未知']) {
  expect(sec.includes(label), `review state label present: ${label}`)
}
const absCtx = Array.from(sec.matchAll(/.{0,20}绝对安全.{0,12}/g)).map((m) => m[0])
const absOk = absCtx.every((c) => /不等于|不把|不承诺|不是/.test(c))
expect(absOk, `page never claims 绝对安全 outside a disclaimer (contexts: ${JSON.stringify(absCtx)})`)
expect(sec.includes('未核验'), 'signature badge shows 未核验')
expect(sec.includes('可信来源白名单'), 'trusted sources list section')
expect(sec.includes('github.com/acme/qf-plugin'), 'seeded reviewed source listed')

// expand the first source
const expandBtn = page.locator('section[aria-label="可信来源白名单"] button[aria-expanded="false"]').first()
if (await expandBtn.count()) {
  await expandBtn.scrollIntoViewIfNeeded()
  await expandBtn.click()
  await page.waitForTimeout(500)
  await shot('security-source-detail')
  const detail = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
  expect(detail.includes('依赖列表'), 'expanded source shows dependencies')
  expect(detail.includes('声明的权限'), 'expanded source shows declared permissions')
  expect(detail.includes('版本对比与回滚'), 'source detail exposes real version/diff/rollback button')
  expect(detail.includes('来源文件清单'), 'source detail exposes real file inventory button')
  const versionBtn = page.getByRole('button', { name: /版本对比与回滚/ }).first()
  if (await versionBtn.count()) {
    await versionBtn.click()
    await page.waitForTimeout(900)
    const histText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
    expect(histText.includes('来源版本、差异与回滚'), 'source history dialog opens')
    expect(histText.includes('回滚到此版本') || histText.includes('选择两个不同的版本'), 'source history dialog lists versions or diff controls')
    await shot('security-source-history')
    const closeBtn = page.locator('dialog[open]').getByRole('button', { name: /^关闭$/ }).first()
    if (await closeBtn.count()) await closeBtn.click()
    await page.waitForTimeout(400)
  }
} else notes.push('no expandable source row (empty list?)')

// register source via UI: empty name -> inline error; fill -> pending
await goto('/security', 1500)
await page.getByRole('button', { name: /登记来源/ }).click()
await page.waitForTimeout(400)
await page.getByRole('button', { name: /登记为待审核/ }).click()
await page.waitForTimeout(300)
expect(await page.getByRole('alert').filter({ hasText: /来源名称/ }).count() > 0, 'empty source name shows an inline error')
const uniqueName = `smoke.local/plugin-${Date.now().toString(36)}`
await page.locator('#source-name').fill(uniqueName)
await page.locator('#source-publisher').fill('smoke')
await page.locator('#source-version').fill('0.1.0')
await page.getByLabel('网络读取').check()
await shot('security-source-form')
await page.getByRole('button', { name: /登记为待审核/ }).click()
await page.waitForTimeout(1200)
sec = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(sec.includes(uniqueName), 'newly registered source appears in the list')
expect(sec.includes('待审核'), 'new source starts as 待审核')

// approve only the row just registered (find its card by the unique name)
const newRow = page.getByText(uniqueName, { exact: true }).first().locator('xpath=ancestor::div[contains(@class,"rounded-\[8px\]")][1]')
const approveBtn = newRow.locator('button', { hasText: '审核通过' }).first()
if (await approveBtn.count()) {
  await approveBtn.scrollIntoViewIfNeeded()
  await approveBtn.click()
  await page.waitForTimeout(1000)
  const afterText = (await newRow.innerText()).replace(/\s+/g, ' ')
  expect(afterText.includes('已审核'), 'approving the new pending source flips it to 已审核')
  notes.push('clicked approve on the newly registered source')
} else notes.push('approve button not found for the new source row')

// approval dialog creates a real pending approval (backend policy decides on approve/reject)
await page.getByRole('button', { name: /^操作审批$/ }).first().click()
await page.waitForTimeout(400)
await shot('security-approval-dialog')
expect(await page.getByText('审批由后端策略判定').count() > 0, 'approval dialog explains backend policy enforcement')
await page.getByRole('button', { name: /提交审批申请/ }).click()
await page.waitForTimeout(300)
expect(await page.getByRole('alert').filter({ hasText: /审批对象/ }).count() > 0, 'approval dialog validates target')
await page.locator('#approval-subject').fill('npm install smoke-demo')
await page.getByRole('button', { name: /提交审批申请/ }).click()
await page.waitForTimeout(1200)
await shot('security-overview-after-approval')
const pendingText = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(pendingText.includes('待处理审批') && pendingText.includes('npm install smoke-demo'), 'pending approval appears in the pending list')
const approveApproval = page.locator('ul[aria-label="待处理审批列表"] li', { hasText: 'npm install smoke-demo' }).getByRole('button', { name: /^批准$/ }).first()
if (await approveApproval.count()) {
  await approveApproval.click()
  await page.waitForTimeout(350)
  await page.locator('dialog[open]').getByRole('button', { name: /^批准$/ }).click()
  await page.waitForTimeout(1000)
  const approvals = await fetch(`${api}/api/security/approvals?state=approved`).then((r) => r.json()).catch(() => null)
  expect(!!approvals && approvals.approvals.some((a) => a.target === 'npm install smoke-demo'), 'approved decision is persisted by the backend')
} else notes.push('pending approval row/button not found')

// audit log: filters + export (probe event with a token to prove backend redaction on write)
await fetch(`${api}/api/security/events`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    kind: 'approval',
    severity: 'warn',
    actor: 'smoke',
    subject: 'redaction-probe',
    action: 'approval.probe',
    detail: 'probe token sk-live-DEADBEEF',
    scope: 'global',
    outcome: 'ok',
  }),
})
await page.getByRole('button', { name: /^刷新$/ }).first().click()
await page.waitForTimeout(900)
const audit = page.locator('section').filter({ has: page.getByRole('heading', { name: '安全审计日志' }) }).first()
await page.getByLabel('按事件类型筛选').selectOption('approval')
await page.waitForTimeout(900)
const auditText = (await audit.innerText()).replace(/\s+/g, ' ')
expect(auditText.includes('approval.request') || auditText.includes('approval.approve'), 'audit log filtered by approval kind shows approval actions')
await page.getByLabel('按事件类型筛选').selectOption('')
await page.waitForTimeout(700)
const downloadPromise = page.waitForEvent('download', { timeout: 5000 }).catch(() => null)
await page.getByRole('button', { name: /导出当前筛选/ }).click()
const download = await downloadPromise
expect(!!download, 'audit CSV export triggers a download (server export)')
if (download) {
  const p = await download.path()
  const csv = fs.readFileSync(p, 'utf8')
  expect(csv.startsWith('\uFEFF'), 'CSV export has UTF-8 BOM')
  expect(csv.replace(/^\uFEFF/, '').startsWith('id,at,kind,severity,actor,subject,action,detail,scope,outcome,extra'), 'CSV export has the backend header row')
  expect(!csv.includes('sk-live-DEADBEEF'), 'CSV export contains only redacted secrets')
  expect(csv.includes('***REDACTED***'), 'redacted placeholder appears in exported audit detail')
}
await page.locator('section').filter({ has: page.getByRole('heading', { name: '安全审计日志' }) }).first().scrollIntoViewIfNeeded()
await page.waitForTimeout(300)
await shot('security-audit')

// extensions page still reachable and points to capability centre
await goto('/extensions', 1200)
const ext = (await page.locator('body').innerText()).replace(/\s+/g, ' ')
expect(ext.includes('能力中心'), 'extensions page points to the capability centre')
await shot('extensions-updated')

// command palette deep links
await page.keyboard.press('Control+K')
await page.waitForTimeout(400)
await page.keyboard.type('安全中心')
await page.waitForTimeout(400)
await shot('command-palette-security')
await page.keyboard.press('Enter')
await page.waitForTimeout(1200)
expect(page.url().includes('/security'), `command palette navigates to /security (got ${page.url()})`)

console.log('\n--- notes ---')
for (const n of notes) console.log(n)
console.log('\n--- errors ---')
if (errors.length === 0) console.log('none')
for (const e of errors) console.log(e)
await browser.close()
console.log(`\nRESULT: ${failed.length === 0 && errors.length === 0 ? 'PASS' : 'FAIL'} (${failed.length} failed assertions, ${errors.length} errors)`)
process.exit(failed.length === 0 && errors.length === 0 ? 0 : 1)
