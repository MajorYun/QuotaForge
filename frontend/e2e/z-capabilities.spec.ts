import { expect, request as apiRequest, test, type APIRequestContext } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * Phase-3 end-to-end coverage: capability centre (experts / skills / plugins / devtools)
 * and security centre (overview / trusted sources / approval / audit log) against the
 * isolated backend started by playwright.config.ts (fresh data dir on port 8876).
 *
 * File name starts with `z-` on purpose: the specs share one backend instance and run
 * in file-name order, so `workbench.spec.ts` runs first from an empty workspace (it
 * asserts the first-run guide) and this spec runs afterwards against the same data.
 * It is still self-sufficient when run alone: `ensureTeam` creates a team via the API
 * if none exists, and `afterAll` removes the custom experts + MCP servers it created.
 */

const API = 'http://127.0.0.1:8876'
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const pythonExe = (process.env.QF_PYTHON || (process.platform === 'win32' ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe') : 'python')).replace(/\\/g, '/')
const fakeMcp = path.join(repoRoot, 'backend', 'tests', 'fake_mcp_server.py').replace(/\\/g, '/')

const stamp = Date.now().toString(36)
const expertName = `E2E 安全评审专家-${stamp}`
const copyName = `${expertName}（副本）`
const mcpLabel = `E2E Fake MCP ${stamp}`
const sourceName = `e2e.local/plugin-${stamp}`
const rawSecret = `sk-live-E2E${stamp}`

const state: { teamId: number | null; teamCreated: boolean; mcpCreated: boolean } = {
  teamId: null,
  teamCreated: false,
  mcpCreated: false,
}

async function ensureTeam(request: APIRequestContext): Promise<void> {
  if (state.teamId !== null) return
  const teams = (await (await request.get(`${API}/api/teams`)).json()).teams as Array<{ id: number }>
  if (teams.length > 0) {
    state.teamId = teams[0].id
    return
  }
  const accounts = (await (await request.get(`${API}/api/accounts`)).json()).accounts as Array<{ id: number; provider_id: number; is_mock?: boolean }>
  const mock = accounts.find((a) => a.is_mock) ?? accounts[0]
  if (!mock) throw new Error('e2e backend has no account; cannot create a team for the expert flow')
  // B2: team creation requires explicit per-role bindings (no implicit account-wide model selection).
  const bindings = ['architect', 'art_director', 'developer', 'qa', 'reviewer', 'release_engineer'].map((template_key) => ({
    template_key,
    provider_id: mock.provider_id,
    account_id: mock.id,
  }))
  const res = await request.post(`${API}/api/teams`, {
    data: { name: `E2E 能力中心团队 ${stamp}`, description: 'capabilities e2e', bindings },
  })
  expect(res.status(), await res.text()).toBe(201)
  const team = (await res.json()) as { id: number }
  state.teamId = team.id
  state.teamCreated = true
}

async function findExperts(request: APIRequestContext, query: string): Promise<any[]> {
  const res = await request.get(`${API}/api/experts?query=${encodeURIComponent(query)}`)
  expect(res.ok()).toBeTruthy()
  return (await res.json()).experts as any[]
}

test.describe('能力中心与安全中心', () => {
  test.describe.configure({ mode: 'serial' })

  test.afterAll(async () => {
    const ctx = await apiRequest.newContext()
    try {
      if (state.mcpCreated) {
        const servers = (await (await ctx.get(`${API}/api/extensions/mcp`)).json()).servers as Array<{ id: number; label?: string; name?: string }>
        for (const s of servers) {
          if ((s.label ?? '').includes(stamp) || (s.name ?? '').includes(stamp)) {
            await ctx.delete(`${API}/api/extensions/mcp/${s.id}`)
          }
        }
      }
      if (state.teamId !== null) {
        // Delete only the custom experts created by this spec. The team itself is never
        // deleted: SQLite foreign keys are off on this backend, so deleting a team would
        // leave orphan roles behind (and a re-created team could reuse the same id).
        const experts = (await (await ctx.get(`${API}/api/experts`)).json()).experts as Array<{
          id: string; name: string; builtin: boolean; team_id: number | null; role_id: number | null
        }>
        for (const e of experts) {
          const own = e.team_id === state.teamId && !e.builtin && e.role_id !== null
          if (own && (e.name.includes(stamp) || e.name.includes('（副本）'))) await ctx.delete(`${API}/api/experts/${e.id}`)
        }
      }
    } finally {
      await ctx.dispose()
    }
  })

  test('能力中心：专家创建、编辑、提示词、复制、收藏与删除', async ({ page, request }) => {
    await ensureTeam(request)

    await page.goto('/capabilities')
    await expect(page.getByRole('heading', { name: '能力中心' })).toBeVisible()

    // module tabs + WAI-ARIA keyboard navigation (arrow keys move selection and focus)
    const tabs = page.getByRole('tablist', { name: '能力中心模块' }).getByRole('tab')
    await expect(tabs).toHaveCount(4)
    await expect(page.getByRole('tab', { name: /专家管理/ })).toHaveAttribute('aria-selected', 'true')
    await page.getByRole('tab', { name: /专家管理/ }).focus()
    await page.keyboard.press('ArrowRight')
    await expect(page.getByRole('tablist', { name: '能力中心模块' }).getByRole('tab', { name: /Skills/ })).toHaveAttribute('aria-selected', 'true')
    await expect(page).toHaveURL(/tab=skills/)
    await page.keyboard.press('ArrowLeft')
    await expect(page.getByRole('tab', { name: /专家管理/ })).toHaveAttribute('aria-selected', 'true')
    await expect(page).toHaveURL(/tab=experts/)

    // expert list comes from GET /api/experts (6 built-in templates + team roles)
    const list = page.getByRole('list', { name: '专家列表' })
    await expect(list.locator('li').first()).toBeVisible()
    expect(await list.locator('li').count()).toBeGreaterThanOrEqual(6)
    await expect(list.locator('li').first()).toContainText('模板')

    // built-in templates cannot be edited: the button is disabled with an honest title
    const editButton = page.getByRole('button', { name: '编辑', exact: true })
    await expect(editButton).toBeDisabled()
    await expect(editButton).toHaveAttribute('title', /内置模板不可直接编辑/)

    // create a custom expert through the real form (name is required and validated inline)
    await page.getByRole('button', { name: '新建', exact: true }).click()
    const createDialog = page.locator('dialog[open]')
    await expect(createDialog).toContainText('新建自定义专家')
    await expect(createDialog.locator('#expert-name')).toHaveAttribute('aria-invalid', 'true')
    await expect(createDialog.getByRole('alert')).toContainText('请填写专家名称')
    await createDialog.locator('#expert-name').fill(expertName)
    await createDialog.locator('#expert-title').fill('Security Reviewer')
    await createDialog.locator('#expert-category').selectOption('security')
    await createDialog.locator('#expert-desc').fill('由 Playwright 端到端用例创建的自定义专家')
    await createDialog.getByLabel(/运行测试/).check()
    await createDialog.getByLabel('自定义工具名').fill('mcp:e2e:scan*')
    await createDialog.getByRole('button', { name: '添加', exact: true }).click()
    await expect(createDialog.getByText('mcp:e2e:scan*')).toBeVisible()
    await createDialog.locator('#expert-concurrency').fill('2')
    await createDialog.locator('#expert-budget').fill('5')
    await createDialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: expertName })).toBeVisible()
    await expect(page.getByText('自定义专家').first()).toBeVisible()

    // persisted through the API with the chosen category, tools and limits
    const created = (await findExperts(request, expertName)).find((e) => e.name === expertName)
    expect(created).toBeTruthy()
    expect(created.builtin).toBe(false)
    expect(created.categories).toContain('security')
    expect(created.allowed_tools).toContain('run_tests')
    expect(created.allowed_tools).toContain('mcp:e2e:scan*')
    expect(created.max_concurrency).toBe(2)
    expect(created.budget_limit).toBe(5)

    // edit the custom expert (header 编辑 is now enabled); version increments
    await expect(editButton).toBeEnabled()
    await editButton.click()
    const editDialog = page.locator('dialog[open]')
    await expect(editDialog).toContainText(`编辑专家 · ${expertName}`)
    await editDialog.locator('#expert-title').fill('Security Reviewer · Lead')
    await editDialog.getByRole('button', { name: '保存', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: expertName })).toBeVisible()
    await expect(page.getByText('Security Reviewer · Lead · 所属团队', { exact: false })).toBeVisible()
    await expect
      .poll(async () => (await findExperts(request, expertName)).find((e) => e.name === expertName)?.version, { timeout: 10_000 })
      .toBe(2)

    // detail tabs also follow the WAI-ARIA tabs pattern
    const promptTab = page.locator('#expert-tab-prompt')
    await promptTab.focus()
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('#expert-tab-domain')).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('#expert-panel-domain')).toContainText('工具权限（allowed_tools）')
    await page.keyboard.press('ArrowLeft')
    await expect(promptTab).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('#expert-panel-prompt')).toBeVisible()

    // edit the system prompt in Monaco and save a new version
    const editor = page.locator('.monaco-editor').first()
    await expect(editor).toBeVisible({ timeout: 25_000 })
    await editor.click()
    await page.keyboard.press('Control+A')
    await page.keyboard.type(`# ${expertName}\n只做安全评审，输出可验证的结论。`)
    const savePrompt = page.getByRole('button', { name: '保存并生成新版本' })
    await expect(savePrompt).toBeVisible({ timeout: 15_000 })
    await savePrompt.click()
    await expect
      .poll(async () => {
        const found = (await findExperts(request, expertName)).find((e) => e.name === expertName)
        return { version: found?.version, prompt: found?.system_prompt as string | undefined }
      }, { timeout: 15_000 })
      .toMatchObject({ version: 3 })
    const savedPrompt = (await findExperts(request, expertName)).find((e) => e.name === expertName)?.system_prompt as string
    expect(savedPrompt).toContain('只做安全评审')
    // each PATCH writes a RoleVersion snapshot: v1 create, v2 config edit, v3 prompt edit
    const versionRows = page.locator('.qf-table tbody tr')
    await expect(versionRows.first()).toContainText('v3')
    await expect(versionRows).toHaveCount(3)
    const v1Row = versionRows.filter({ has: page.locator('td.mono', { hasText: /^v1$/ }) })
    await v1Row.getByRole('button', { name: '与最新对比' }).click()
    await expect(page.getByText('对比：v1 → v3')).toBeVisible()
    await expect(page.locator('.mono.max-h-\\[220px\\]')).toContainText('只做安全评审')
    await page.getByRole('button', { name: '取消对比' }).click()
    await expect(page.getByText('对比：v1 → v3')).toHaveCount(0)

    // duplicate -> copy is a real role, then delete it via the confirmation dialog
    await page.getByRole('button', { name: '复制', exact: true }).click()
    await expect(page.getByRole('heading', { name: copyName })).toBeVisible({ timeout: 10_000 })
    await page.getByRole('button', { name: '删除', exact: true }).click()
    const deleteDialog = page.locator('dialog[open]')
    await expect(deleteDialog).toContainText(`删除专家「${copyName}」？`)
    await deleteDialog.getByRole('button', { name: '删除', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => (await findExperts(request, copyName)).some((e) => e.name === copyName), { timeout: 10_000 })
      .toBe(false)

    // favorite + favorite-only filter
    await page.getByLabel('搜索专家').fill(expertName)
    await list.getByRole('button', { name: new RegExp(expertName) }).first().click()
    await expect(page.getByRole('heading', { name: expertName })).toBeVisible()
    await page.getByRole('button', { name: '收藏', exact: true }).click()
    await expect(page.getByRole('button', { name: '已收藏', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await page.getByLabel('搜索专家').fill('')
    await page.getByRole('button', { name: '只看收藏' }).click()
    await expect(list.locator('li')).toHaveCount(1)
    await expect(list).toContainText(expertName)
    await page.getByRole('button', { name: '只看收藏' }).click()
    await expect(list.locator('li').first()).toBeVisible()
  })

  test('能力中心：Skills 只读矩阵、MCP 注册与真实握手、开发工具能力矩阵', async ({ page, request }) => {
    await page.goto('/capabilities?tab=skills')
    await expect(page.getByRole('tablist', { name: '能力中心模块' }).getByRole('tab', { name: /Skills/ })).toHaveAttribute('aria-selected', 'true')

    const skillList = page.getByRole('list', { name: '技能列表' })
    await expect(skillList.locator('li').first()).toBeVisible()
    expect(await skillList.locator('li').count()).toBeGreaterThanOrEqual(2)
    await skillList.locator('li button').first().click()

    // real read-only SKILL.md content comes from GET /api/skills/{key}/file (local skill directory)
    await expect(page.getByText('SKILL.md 预览（只读）')).toBeVisible()
    await expect(page.getByText(/sha256 [0-9a-f]{12}…/)).toBeVisible({ timeout: 15_000 })
    const attachments = page.getByRole('list', { name: '技能附件列表' })
    await expect(attachments).toBeVisible()
    await expect(attachments).toContainText('SKILL.md')
    await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 20_000 })

    // a skill without a local directory is reported honestly (404 from the backend, no fabricated content)
    await skillList.locator('li button').nth(1).click()
    await expect(page.getByText('无法读取 SKILL.md 原文', { exact: true })).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('本机未检测到该技能的本地目录（未安装），无法读取 SKILL.md 原文')).toBeVisible()
    // back to the installed skill for the capability matrix checks
    await skillList.locator('li button').first().click()
    await expect(page.getByText('SKILL.md 预览（只读）')).toBeVisible()

    // managed-skill lifecycle is available now: the install action is enabled and the capability matrix reports available
    await expect(page.getByRole('button', { name: '安装', exact: true }).first()).toBeEnabled()
    const matrix = page.locator('section', { hasText: '能力矩阵（后端声明）' }).first()
    await expect(matrix).toContainText('read_file')
    await expect(matrix).toContainText('edit_skill_md')
    await expect(matrix).toContainText('可用')

    // enable-scope panel is read-only and points at the missing backend endpoints
    const scopeToggle = page.getByRole('button', { name: '启用范围', exact: true })
    await expect(scopeToggle).toHaveAttribute('aria-expanded', 'false')
    await scopeToggle.click()
    await expect(scopeToggle).toHaveAttribute('aria-expanded', 'true')
    await expect(page.getByText('启用范围（按专家 / 项目）')).toBeVisible()
    await expect(page.getByText('PUT /api/skills/{key}/scope').first()).toBeVisible()

    // a reviewed trusted source so the MCP server can bind to it (backend enforces the source policy);
    // created before opening the plugins tab so the freshly mounted source selector includes it
    const boundSourceName = `e2e.local/bound-${stamp}`
    const srcRes = await request.post(`${API}/api/security/sources`, {
      data: { name: boundSourceName, kind: 'mcp', publisher: 'e2e', version: '0.1.0', review_state: 'pending' },
    })
    expect(srcRes.status(), await srcRes.text()).toBe(201)
    const boundSource = await srcRes.json()
    const approveRes = await request.post(`${API}/api/security/sources/${boundSource.id}/approve`, {})
    expect(approveRes.ok()).toBeTruthy()

    // plugins: connectors are marked unavailable, MCP servers can be registered + checked for real
    await page.goto('/capabilities?tab=plugins')
    // the connectors + extension catalog hub now shows real connector records
    await page.getByRole('button', { name: '连接器 · 扩展目录' }).click()
    await expect(page.getByRole('heading', { name: '连接器与扩展目录' })).toBeVisible()
    const hub = page.locator('section[aria-label="连接器"]')
    await expect(hub).toContainText('GitHub')
    await expect(hub).toContainText('未授权')
    await expect(page.locator('section[aria-label="扩展目录"]')).toBeVisible()
    // back to the MCP list for the register flow below
    await page.getByRole('button', { name: 'MCP 服务器', exact: true }).click()

    await page.getByRole('button', { name: '注册', exact: true }).click()
    const mcpDialog = page.locator('dialog[open]')
    await expect(mcpDialog).toContainText('注册 MCP 服务器（stdio）')
    await mcpDialog.locator('#mcp-label').fill(mcpLabel)
    await mcpDialog.locator('#mcp-command').fill(`${pythonExe} ${fakeMcp}`)
    await mcpDialog.getByLabel('参数 1').fill('ok')
    await mcpDialog.locator('#mcp-source').selectOption(String(boundSource.id))
    await expect(mcpDialog.locator('#mcp-enabled')).toBeChecked()
    await mcpDialog.getByRole('button', { name: '测试连接（不保存）' }).click()
    const probe = mcpDialog.getByRole('status')
    await expect(probe).toContainText('测试连接成功（未保存）', { timeout: 40_000 })
    await expect(probe).toContainText('2025-06-18')
    await expect(probe).toContainText('echo')
    await expect(probe).toContainText('add')

    await mcpDialog.getByRole('button', { name: '注册', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    state.mcpCreated = true
    await expect(page.getByRole('heading', { name: mcpLabel })).toBeVisible()
    await expect(page.getByText('未检查').first()).toBeVisible()
    // the bound source and its live review state are shown in the detail panel
    await expect(page.getByText('来源绑定')).toBeVisible()
    await expect(page.getByText(boundSourceName).first()).toBeVisible()
    const listed = ((await (await request.get(`${API}/api/extensions/mcp`)).json()).servers as any[]).find(
      (x) => x.label === mcpLabel,
    )
    expect(listed.source_id).toBe(boundSource.id)
    expect(listed.source_state).toBe('reviewed')

    // real handshake stores protocol version + discovered tools
    await page.getByRole('button', { name: '连接测试', exact: true }).click()
    await expect(page.getByText('已连接').first()).toBeVisible({ timeout: 40_000 })
    await expect(page.getByText('2025-06-18').first()).toBeVisible()
    await expect(page.getByText('echo', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('add', { exact: true }).first()).toBeVisible()

    // disable -> check is blocked; enable -> check is available again
    await page.getByRole('button', { name: '停用', exact: true }).click()
    await expect(page.getByText('已停用').first()).toBeVisible()
    await expect(page.getByRole('button', { name: '连接测试', exact: true })).toBeDisabled()
    await page.getByRole('button', { name: '启用', exact: true }).click()
    await expect(page.getByRole('button', { name: '连接测试', exact: true })).toBeEnabled()

    // delete the server through the confirmation dialog
    await page.getByRole('button', { name: '删除', exact: true }).click()
    const delMcp = page.locator('dialog[open]')
    await expect(delMcp).toContainText(`删除 MCP 服务器「${mcpLabel}」？`)
    await delMcp.getByRole('button', { name: '删除', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => {
        const servers = (await (await request.get(`${API}/api/extensions/mcp`)).json()).servers as Array<{ label: string }>
        return servers.some((s) => s.label === mcpLabel)
      }, { timeout: 10_000 })
      .toBe(false)
    state.mcpCreated = false

    // devtools matrix is honest about the missing debugger
    await page.goto('/capabilities?tab=devtools')
    await expect(page.getByRole('heading', { name: '开发工具能力矩阵' })).toBeVisible()
    // every capability in the matrix is now backed: debug is a real pdb bridge and git is guarded for writes
    await expect(page.getByText('调试', { exact: true }).first()).toBeVisible()
    await expect(page.getByText(/Python pdb/).first()).toBeVisible()
    await expect(page.getByRole('region', { name: '调试会话' })).toBeVisible()
    await expect(page.getByText('本次调用能力（按任务加载）', { exact: true })).toBeVisible()
    await expect(page.getByText('资源消耗与测试结果', { exact: true })).toBeVisible()
  })

  test('安全中心：来源登记审核、隔离停用、操作审批决策与审计日志导出', async ({ page, request }) => {
    await page.goto('/security')
    await expect(page.getByRole('heading', { name: '安全中心' })).toBeVisible()

    // honesty statements come from the backend and are shown verbatim
    await expect(page.getByText('不以下载量、星标或第三方安全徽章作为可信依据', { exact: false }).first()).toBeVisible()
    await expect(page.getByText('不代表安全或已签名', { exact: false }).first()).toBeVisible()
    await expect(page.getByText('扫描通过不等于绝对安全', { exact: false }).first()).toBeVisible()
    const stats = page.locator('section[aria-label="可信来源状态统计"]')
    for (const label of ['内置可信', '已审核', '待审核', '风险发现', '来源未知', '已禁用']) {
      await expect(stats).toContainText(label)
    }
    await expect(page.getByRole('button', { name: '登记来源' })).toBeVisible()

    // register a source: empty name is rejected inline, valid payload lands in pending
    await page.getByRole('button', { name: '登记来源' }).click()
    const sourceDialog = page.locator('dialog[open]')
    await expect(sourceDialog).toContainText('登记可信来源')
    await sourceDialog.getByRole('button', { name: '登记为待审核' }).click()
    await expect(sourceDialog.getByRole('alert').filter({ hasText: '请填写来源名称' }).last()).toContainText('请填写来源名称')
    await sourceDialog.locator('#source-name').fill(sourceName)
    await sourceDialog.locator('#source-url').fill(`https://e2e.local/plugin-${stamp}`)
    await sourceDialog.locator('#source-publisher').fill('e2e-publisher')
    await sourceDialog.locator('#source-version').fill('0.1.0')
    await sourceDialog.locator('#source-commit').fill('abc123def4567890abc123def4567890abc12345')
    await sourceDialog.locator('#source-checksum').fill(`sha256:e2e${stamp}`)
    await sourceDialog.locator('#source-deps').fill('left-pad@1.3.0\nlodash@4.17.21')
    await sourceDialog.getByLabel('网络读取').check()
    await sourceDialog.getByLabel('执行命令').check()
    await sourceDialog.getByRole('button', { name: '登记为待审核' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(page.getByText('来源已登记')).toBeVisible()

    // the whitelist row is strictly inside the trusted-sources section
    const whitelist = page.locator('section[aria-label="可信来源白名单"]')
    const row = whitelist.getByText(sourceName, { exact: true }).first().locator('xpath=ancestor::div[contains(@class,"rounded-[8px]")][1]')
    await expect(row).toContainText('待审核')
    await expect(row).toContainText('未核验')
    await expect(row).toContainText('校验值 sha256:')
    await expect(row).toContainText('2 个依赖')
    await expect(row).toContainText('2 项权限')

    // expand details: dependencies, permissions and unavailable actions are shown
    await row.getByRole('button', { name: `展开 ${sourceName} 详情` }).click()
    await expect(row).toContainText('依赖列表')
    await expect(row).toContainText('left-pad@1.3.0')
    await expect(row).toContainText('声明的权限')
    await expect(row).toContainText('network.read')
    await expect(row.getByRole('button', { name: /版本对比与回滚/ })).toBeVisible()
    await expect(row.getByRole('button', { name: /来源文件清单/ })).toBeVisible()
    // open the version diff dialog: metadata snapshots exist from create + approve
    await row.getByRole('button', { name: /版本对比与回滚/ }).click()
    const historyDialog = page.locator('dialog[open]')
    await expect(historyDialog).toContainText('来源版本、差异与回滚')
    await expect(historyDialog).toContainText('当前 v')
    await historyDialog.getByRole('button', { name: '关闭', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)

    // approve: pending -> reviewed through the real endpoint
    await row.getByRole('button', { name: '审核通过' }).click()
    await expect(row).toContainText('已审核')
    const sourcesAfterApprove = (await (await request.get(`${API}/api/security/sources`)).json()).sources as any[]
    const reviewed = sourcesAfterApprove.find((s) => s.name === sourceName)
    expect(reviewed.review_state).toBe('reviewed')
    expect(reviewed.reviewed_at).toBeTruthy()

    // lock / unlock via PATCH
    await row.getByRole('button', { name: '锁定', exact: true }).click()
    await expect(row).toContainText('已锁定')
    await row.getByRole('button', { name: '解锁', exact: true }).click()
    await expect(row).not.toContainText('已锁定')

    // quarantine from the expanded detail: real POST /api/security/sources/{id}/quarantine
    await row.getByRole('button', { name: '隔离处置' }).click()
    const quarantineDialog = page.locator('dialog[open]')
    await expect(quarantineDialog).toContainText(`隔离处置「${sourceName}」？`)
    await quarantineDialog.getByRole('button', { name: '隔离处置' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(row).toContainText('已禁用')
    await expect(row).toContainText('已锁定')
    const quarantined = ((await (await request.get(`${API}/api/security/sources`)).json()).sources as any[]).find(
      (s) => s.name === sourceName,
    )
    expect(quarantined.review_state).toBe('disabled')
    expect(quarantined.locked).toBe(true)

    // reset (revoke trust) -> back to unknown, with its own confirmation
    await row.getByRole('button', { name: '重置', exact: true }).click()
    const revokeDialog = page.locator('dialog[open]')
    await expect(revokeDialog).toContainText(`撤销对「${sourceName}」的信任？`)
    await revokeDialog.getByRole('button', { name: '撤销信任', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(row).toContainText('来源未知')
    // backend allows approving unknown/risk sources after review
    await row.getByRole('button', { name: '审核通过' }).click()
    await expect(row).toContainText('已审核')

    // emergency disable requires confirmation and locks the source
    await row.getByRole('button', { name: '紧急停用' }).click()
    const disableDialog = page.locator('dialog[open]')
    await expect(disableDialog).toContainText(`紧急停用「${sourceName}」？`)
    await disableDialog.getByRole('button', { name: '紧急停用' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(row).toContainText('已禁用')
    await expect(row).toContainText('已锁定')
    await row.getByRole('button', { name: '重置', exact: true }).click()
    await page.locator('dialog[open]').getByRole('button', { name: '撤销信任', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(row).toContainText('来源未知')

    // operation approval: submit a pending request whose reason contains a secret (redacted on read)
    await page.getByRole('button', { name: '操作审批' }).click()
    const approvalDialog = page.locator('dialog[open]')
    await expect(approvalDialog).toContainText('审批由后端策略判定')
    await approvalDialog.getByRole('button', { name: '提交审批申请' }).click()
    await expect(approvalDialog.getByRole('alert').first()).toContainText('审批对象')
    await expect(approvalDialog.locator('#approval-action')).toHaveValue('source.enable')
    await approvalDialog.locator('#approval-subject').fill(sourceName)
    await approvalDialog.locator('#approval-permission').fill('启用该来源并允许绑定其 MCP 服务器')
    await approvalDialog.locator('#approval-detail').fill(`申请启用来源；临时令牌 ${rawSecret}`)
    await approvalDialog.getByRole('button', { name: '提交审批申请' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(page.getByText('审批申请已提交')).toBeVisible()
    const pendingList = page.getByRole('list', { name: '待处理审批列表' })
    const pendingItem = pendingList.locator('li', { hasText: sourceName }).first()
    await expect(pendingItem).toContainText('source.enable')
    await expect(pendingItem).toContainText('待批准')
    await expect(pendingItem).toContainText('***REDACTED***')
    expect(await pendingItem.innerText()).not.toContain(rawSecret)

    // approve the request -> backend marks it approved and writes an audit event
    await pendingItem.getByRole('button', { name: '批准', exact: true }).click()
    const approveDialog = page.locator('dialog[open]')
    await expect(approveDialog).toContainText(`批准操作审批「${sourceName}」？`)
    await approveDialog.getByRole('button', { name: '批准', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => {
        const data = await (await request.get(`${API}/api/security/approvals?state=approved`)).json()
        return data.approvals.some((a: any) => a.action === 'source.enable' && a.target === sourceName)
      }, { timeout: 10_000 })
      .toBe(true)
    await expect(pendingList.locator('li', { hasText: sourceName })).toHaveCount(0)

    // submit another request and reject it
    await page.getByRole('button', { name: '操作审批' }).click()
    const rejectDialog = page.locator('dialog[open]')
    await expect(rejectDialog.locator('#approval-action')).toHaveValue('source.enable')
    await rejectDialog.locator('#approval-action').selectOption('mcp.enable')
    await rejectDialog.locator('#approval-subject').fill('mcp.demo')
    await rejectDialog.getByRole('button', { name: '提交审批申请' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    const rejectItem = pendingList.locator('li', { hasText: 'mcp.demo' }).first()
    await expect(rejectItem).toContainText('mcp.enable')
    await rejectItem.getByRole('button', { name: '拒绝', exact: true }).click()
    const rejectConfirm = page.locator('dialog[open]')
    await expect(rejectConfirm).toContainText('拒绝操作审批「mcp.demo」？')
    await rejectConfirm.getByRole('button', { name: '拒绝', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => {
        const data = await (await request.get(`${API}/api/security/approvals?state=rejected`)).json()
        return data.approvals.some((a: any) => a.action === 'mcp.enable' && a.target === 'mcp.demo')
      }, { timeout: 10_000 })
      .toBe(true)

    // an audit event containing a secret is redacted on write (proves CSV export redaction end to end)
    const probeRes = await request.post(`${API}/api/security/events`, {
      data: {
        kind: 'approval',
        severity: 'warn',
        actor: 'e2e',
        subject: 'redaction-probe',
        action: 'approval.probe',
        detail: `probe token ${rawSecret}`,
        scope: 'global',
        outcome: 'ok',
      },
    })
    expect(probeRes.status(), await probeRes.text()).toBe(201)

    // audit log: filter, redaction, server CSV export and server-side search
    const audit = page.locator('section').filter({ has: page.getByRole('heading', { name: '安全审计日志' }) })
    await expect(audit).toContainText(/共 \d+ 条/)
    await audit.getByLabel('按事件类型筛选').selectOption('approval')
    await expect(audit.getByText('approval.approve').first()).toBeVisible({ timeout: 10_000 })
    await expect(audit.getByText('approval.probe').first()).toBeVisible()
    await expect(audit.getByText(/\*\*\*REDACTED\*\*\*/).first()).toBeVisible()
    expect(await audit.locator('tbody').innerText()).not.toContain(rawSecret)

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      audit.getByRole('button', { name: /导出当前筛选/ }).click(),
    ])
    expect(download.suggestedFilename()).toMatch(/^quotaforge-security-audit-.*\.csv$/)
    const downloadPath = await download.path()
    const csv = fs.readFileSync(downloadPath, 'utf8')
    expect(csv.startsWith('\uFEFF')).toBe(true)
    expect(csv.replace(/^\uFEFF/, '')).toMatch(/^id,at,kind,severity,actor,subject,action,detail,scope,outcome,extra\r?\n/)
    expect(csv).toContain('approval.approve')
    expect(csv).toContain('approval.probe')
    expect(csv).toContain('***REDACTED***')
    expect(csv).not.toContain(rawSecret)
    await expect(audit.getByText(/已导出/)).toBeVisible()

    await audit.getByLabel('搜索审计日志').fill('redaction-probe')
    await audit.getByLabel('搜索审计日志').press('Enter')
    await expect(audit.getByText('approval.probe').first()).toBeVisible()

    // command palette deep link reaches the security centre
    await page.keyboard.press('Control+K')
    const palette = page.locator('dialog[open]')
    await palette.getByLabel('搜索或输入命令').fill('安全中心')
    await palette.getByLabel('搜索或输入命令').press('Enter')
    await expect(page).toHaveURL(/\/security$/)
    await expect(page.getByRole('heading', { name: '安全中心' })).toBeVisible()
  })
})
