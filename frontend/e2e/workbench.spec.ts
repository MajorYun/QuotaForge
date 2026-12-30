import { expect, test } from '@playwright/test'
import path from 'node:path'
import os from 'node:os'

const API = 'http://127.0.0.1:8876'
const projectDir = path.join(os.tmpdir(), 'quotaforge-e2e-ws', `desktop-demo-${Date.now()}`)

async function getTasks(request: any, projectId: number): Promise<any[]> {
  const res = await request.get(`${API}/api/projects/${projectId}/tasks`)
  expect(res.ok()).toBeTruthy()
  return (await res.json()).tasks
}

test.describe.configure({ mode: 'serial' })

test('从空工作区完成团队、项目、计划、执行、审批与后续任务', async ({ page, request }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '控制中心' })).toBeVisible()
  await expect(page.getByText('开始第一次交付')).toBeVisible()

  // 1) one-click mock team (real POST /api/teams)
  await page.getByRole('button', { name: '用模拟账号快速开始' }).click()
  await expect(page.getByText('1 个团队已就绪，6 个角色可分配。')).toBeVisible({ timeout: 15_000 })

  // 2) create a local git project through the real dialog
  await page.getByRole('button', { name: '添加本地项目' }).first().click()
  const projectDialog = page.locator('dialog[open]')
  await expect(projectDialog).toContainText('添加本地项目')
  await projectDialog.getByRole('button', { name: /新建空项目/ }).click()
  await projectDialog.locator('#project-path').fill(projectDir)
  await projectDialog.locator('#project-name').fill('E2E 交付项目')
  await expect(projectDialog.locator('#project-team option').nth(1)).toContainText('默认交付组')
  await projectDialog.locator('#project-team').selectOption({ index: 1 })
  const creation = page.waitForResponse(response =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/projects',
  )
  await projectDialog.getByRole('button', { name: '创建并初始化项目' }).click()
  expect((await creation).status()).toBe(201)
  await expect(page.locator('dialog[open]')).toHaveCount(0, { timeout: 20_000 })
  await expect(page.getByRole('heading', { name: 'E2E 交付项目' })).toBeVisible()

  const projectsRes = await (await request.get(`${API}/api/projects`)).json()
  const project = projectsRes.projects.find((p: any) => p.name === 'E2E 交付项目')
  expect(project).toBeTruthy()
  const projectId: number = project.id

  // 3) generate + review + confirm a plan
  await page.getByRole('button', { name: '生成任务计划' }).click()
  const planDialog = page.locator('dialog[open]')
  await expect(planDialog).toContainText('为目标生成任务计划')
  await planDialog.locator('#plan-requirement').fill(
    '实现桌面端状态栏组件：1. 编写设计说明 docs/status-bar.md；2. 在 src/ 实现状态栏组件；3. 在 tests/ 编写对应测试。',
  )
  await planDialog.getByRole('button', { name: '生成计划草稿' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0, { timeout: 30_000 })
  await expect(page.getByRole('tab', { name: /计划与交付/ })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByText(/计划 #\d+/).first()).toBeVisible()
  await expect(page.getByText('任务分解')).toBeVisible()

  await page.getByRole('button', { name: '确认并开始执行' }).click()
  const confirmPlanDialog = page.locator('dialog[open]')
  await expect(confirmPlanDialog).toContainText('确认计划并开始执行')
  await confirmPlanDialog.getByRole('button', { name: '确认并开始执行' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0)

  await expect
    .poll(async () => {
      const tasks = await getTasks(request, projectId)
      const working = tasks.filter((t: any) => ['pending', 'running', 'auditing', 'rework'].includes(t.status))
      return { working: working.length, awaiting: tasks.filter((t: any) => t.status === 'awaiting_approval').length }
    }, { timeout: 60_000, intervals: [500, 1000, 1500] })
    .toMatchObject({ working: 0, awaiting: expect.any(Number) })
  const settled = await getTasks(request, projectId)
  expect(settled.filter((t: any) => t.status === 'awaiting_approval').length).toBeGreaterThanOrEqual(2)

  // 4) open the live collaboration workspace and inspect the real event stream
  await page.goto('/collab')
  await expect(page.getByLabel('任务树与智能体')).toBeVisible()
  await expect(page.getByTestId('event-stream')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('event-stream')).toContainText('会话')

  // event filter + search operate on real events
  await page.getByLabel('筛选事件类型').selectOption('tests')
  await expect(page.getByTestId('event-stream')).toContainText('测试与验证结果')
  await page.getByLabel('筛选事件类型').selectOption('all')
  await page.getByLabel('搜索事件').fill('不存在的日志关键词-xyz')
  await expect(page.getByText('没有符合筛选条件的事件')).toBeVisible()
  await page.getByRole('button', { name: '重置事件筛选' }).click()
  await expect(page.getByTestId('event-stream').first()).toBeVisible()

  // 5) approve one task through the inspector (with confirmation) — requires merge into base branch
  const inspector = page.getByTestId('inspector')
  await expect(inspector.getByRole('button', { name: '批准合并' })).toBeVisible()
  const selectedBadge = await inspector.locator('.badge', { hasText: '待审批' }).first().isVisible()
  expect(selectedBadge).toBeTruthy()
  await inspector.getByRole('button', { name: '批准合并' }).click()
  const approveDialog = page.locator('dialog[open]')
  await expect(approveDialog).toContainText('批准并合并成果')
  await approveDialog.getByRole('button', { name: '批准并合并' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0, { timeout: 20_000 })

  await expect
    .poll(async () => {
      const tasks = await getTasks(request, projectId)
      return tasks.some((t: any) => t.status === 'done' && !!t.merged_at)
    }, { timeout: 20_000 })
    .toBe(true)

  // 6) create a follow-up task from the composer: real POST /projects/:id/tasks with dependency
  await page.getByLabel('后续任务描述').fill('补充状态栏键盘导航测试')
  await page.getByRole('button', { name: '创建后续任务' }).click()
  await expect(page.getByText('后续任务已创建')).toBeVisible({ timeout: 15_000 })
  const followUp = await expect
    .poll(async () => {
      const tasks = await getTasks(request, projectId)
      return tasks.find((t: any) => t.title === '补充状态栏键盘导航测试') ?? null
    }, { timeout: 15_000 })
    .not.toBeNull()
    .then(async () => {
      const tasks = await getTasks(request, projectId)
      return tasks.find((t: any) => t.title === '补充状态栏键盘导航测试')
    })
  // Manual task creation in the current API does not accept depends_on, so the follow-up is an
  // independent task that records its source task in the description (no fake dependency).
  expect(followUp.description).toContain('来源任务：T-')
  expect(followUp.role_id).toBeTruthy()
})

test('全局命令、主题、看板/依赖图、平台账号、成果、用量与设置交互', async ({ page, request }) => {
  const projectsRes = await (await request.get(`${API}/api/projects`)).json()
  const project = projectsRes.projects.find((p: any) => p.name === 'E2E 交付项目')
  const projectId: number = project.id

  // command palette navigation + theme command
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '控制中心' })).toBeVisible()
  await page.keyboard.press('Control+K')
  const palette = page.locator('dialog[open]')
  await expect(palette.getByLabel('搜索或输入命令')).toBeVisible()
  await expect(palette.getByLabel('搜索或输入命令')).toHaveAttribute('placeholder', /搜索页面、项目、任务、角色、成果/)
  await palette.getByLabel('搜索或输入命令').fill('AI 团队')
  await palette.getByLabel('搜索或输入命令').press('Enter')
  await expect(page).toHaveURL(/\/team$/)
  await expect(page.getByRole('heading', { name: 'AI 团队' })).toBeVisible()

  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.keyboard.press('Control+K')
  await page.locator('dialog[open]').getByLabel('搜索或输入命令').fill('主题')
  await page.locator('dialog[open]').getByLabel('搜索或输入命令').press('Enter')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: '切换到深色主题' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')

  // task views: board + dependency graph
  await page.goto('/tasks')
  await expect(page.getByRole('heading', { name: '任务' })).toBeVisible()
  await page.getByRole('button', { name: '看板' }).click()
  await expect(page.getByText('返工与阻塞')).toBeVisible()
  await expect(page.locator('.badge', { hasText: /^待审批$/ }).first()).toBeVisible()
  await page.getByRole('button', { name: '依赖图' }).click()
  await expect(page.getByText('每个节点是一个任务')).toBeVisible()
  await expect(page.locator('button[title^="T-"]').first()).toBeVisible()

  // collaboration workspace: multiple session tabs + auto-scroll switch
  await page.goto('/collab')
  const tree = page.getByLabel('任务树与智能体')
  await expect(tree.locator('button[title^="T-"]').first()).toBeVisible()
  await tree.locator('button[title^="T-"]').nth(0).click()
  await tree.locator('button[title^="T-"]').nth(1).click()
  const sessionTabs = page.getByLabel('执行会话').getByRole('tab')
  await expect(sessionTabs).toHaveCount(2)
  const scrollSwitch = page.getByRole('switch', { name: /自动滚动/ })
  await expect(scrollSwitch).toHaveAttribute('aria-checked', 'true')
  await scrollSwitch.click()
  await expect(scrollSwitch).toHaveAttribute('aria-checked', 'false')
  await scrollSwitch.click()
  await expect(scrollSwitch).toHaveAttribute('aria-checked', 'true')

  // providers: add a real Codex account and verify the honest "unknown / unsupported" quota state
  await page.goto('/providers')
  await expect(page.getByRole('heading', { name: '平台与账号' })).toBeVisible()
  const codexSection = page.locator('section').filter({ hasText: 'OpenAI Codex' }).first()
  await codexSection.getByRole('button', { name: '新增账号' }).click()
  const accountDialog = page.locator('dialog[open]')
  await accountDialog.locator('#acc-label').fill('E2E ChatGPT 订阅')
  await expect(accountDialog.locator('#acc-auth')).toHaveValue('chatgpt_login')
  await accountDialog.getByRole('button', { name: '添加账号' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0)
  const codexAfter = page.locator('section').filter({ hasText: 'E2E ChatGPT 订阅' }).first()
  await expect(codexAfter).toContainText('未知')
  // Codex now reads real windows through the official App Server login. A freshly created
  // account has no synced numbers yet, so the UI must say so honestly (never invent 0%).
  await expect(codexAfter).toContainText('额度未知，未设置为 0')
  await expect(codexAfter).toContainText('尚无凭据')

  // artifacts: document markdown preview, SVG image preview and code preview
  await page.goto('/artifacts')
  await expect(page.getByRole('heading', { name: '成果中心' })).toBeVisible()
  const treeNav = page.getByLabel('成果目录树')
  await treeNav.getByRole('button', { name: /\.md/ }).first().click()
  await expect(page.locator('.qf-prose').first()).toBeVisible()
  await treeNav.getByRole('button', { name: /\.svg/ }).first().click()
  await expect(page.locator('img').first()).toBeVisible()
  await treeNav.getByRole('button', { name: /\.py/ }).first().click()
  await expect(page.getByText('只读预览').first()).toBeVisible()

  // usage: unit-separated summary + manual usage entry
  await page.goto('/usage')
  await expect(page.getByRole('heading', { name: '用量与资源' })).toBeVisible()
  await expect(page.getByText(/绝不相加/).first()).toBeVisible()
  await page.getByRole('button', { name: '补录用量' }).first().click()
  const usageDialog = page.locator('dialog[open]')
  await usageDialog.locator('#mu-project').selectOption(String(projectId))
  await usageDialog.locator('#mu-credits').fill('12.5')
  await usageDialog.locator('#mu-note').fill('E2E 手动补录')
  await usageDialog.getByRole('button', { name: '保存补录记录' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0)
  await page.getByRole('tab', { name: '明细记录' }).click()
  await expect(page.getByText('E2E 手动补录')).toBeVisible()

  // settings: turning off merge approval requires an explicit confirmation
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: '设置' })).toBeVisible()
  await page.getByRole('button', { name: /调度与审批/ }).click()
  const approvalSwitch = page.getByRole('switch', { name: /必须人工批准|自动合并/ })
  await expect(approvalSwitch).toHaveAttribute('aria-checked', 'true')
  await approvalSwitch.click()
  await expect(approvalSwitch).toHaveAttribute('aria-checked', 'false')
  await page.getByRole('button', { name: '保存调度设置' }).click()
  const confirm = page.locator('dialog[open]')
  await expect(confirm).toContainText('关闭人工合并审批')
  await confirm.getByRole('button', { name: '取消' }).click()
  await expect(page.locator('dialog[open]')).toHaveCount(0)
  // revert the draft, then save normally
  await approvalSwitch.click()
  await page.getByRole('button', { name: '保存调度设置' }).click()
  await expect(page.getByText('运行时设置已保存')).toBeVisible({ timeout: 15_000 })
  const settings = await (await request.get(`${API}/api/settings`)).json()
  expect(settings.runtime.require_merge_approval).toBe(true)

  // every created task eventually settles; no orphaned "running" rows after stop
  await expect
    .poll(async () => {
      const tasks = await getTasks(request, projectId)
      return tasks.filter((t: any) => ['running', 'auditing'].includes(t.status)).length
    }, { timeout: 30_000 })
    .toBe(0)
})
