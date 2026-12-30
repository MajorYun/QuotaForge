import { expect, request as apiRequest, test } from '@playwright/test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * Phase-3 extension coverage (runs after z-capabilities.spec.ts on the shared e2e backend):
 * managed skill lifecycle in the UI (install from dir → edit SKILL.md → version diff → rollback
 * → scope → uninstall), connectors (authorize / tools / revoke), extension catalog install /
 * uninstall, guarded Git write UI, and the Python pdb debug bridge UI.
 */

const API = 'http://127.0.0.1:8876'
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const pythonExe = (process.env.QF_PYTHON || (process.platform === 'win32' ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe') : 'python')).replace(/\\/g, '/')
const fakeMcp = path.join(repoRoot, 'backend', 'tests', 'fake_mcp_server.py').replace(/\\/g, '/')
const stamp = Date.now().toString(36)
const skillKey = `e2e-demo-${stamp}`
const skillName = `E2E 演示技能 ${stamp}`
const tmpRoot = path.join(os.tmpdir(), `qf-e2e-ext-${stamp}`)

test.describe('平台扩展能力（技能管理 / 连接器 / 目录 / Git 写 / 调试）', () => {
  test.describe.configure({ mode: 'serial' })

  test.afterAll(async () => {
    try {
      fs.rmSync(tmpRoot, { recursive: true, force: true })
    } catch {
      /* ignore */
    }
  })

  test('托管技能：安装、编辑 SKILL.md、版本差异、回滚、启用范围与卸载', async ({ page, request }) => {
    const srcDir = path.join(tmpRoot, 'demo-skill')
    fs.mkdirSync(path.join(srcDir, 'scripts'), { recursive: true })
    fs.writeFileSync(
      path.join(srcDir, 'SKILL.md'),
      `---\nname: ${skillName}\nversion: 0.1.0\nlicense: MIT\ndescription: e2e 演示技能\n---\n\n# Demo\n\n第一版内容。\n`,
      'utf-8',
    )
    fs.writeFileSync(path.join(srcDir, 'scripts', 'tool.py'), "print('hi')\n", 'utf-8')

    await page.goto('/capabilities?tab=skills')
    await expect(page.getByRole('tab', { name: /Skills/ })).toHaveAttribute('aria-selected', 'true')

    // install from a local directory through the modal
    await page.getByRole('button', { name: '安装', exact: true }).click()
    const installDialog = page.locator('dialog[open]')
    await expect(installDialog).toContainText('安装托管技能')
    await installDialog.locator('#skill-install-mode').selectOption('dir')
    await installDialog.locator('#skill-install-dir').fill(srcDir)
    await installDialog.locator('#skill-install-key').fill(skillKey)
    await installDialog.getByRole('button', { name: '安装', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: skillName })).toBeVisible()
    await expect(page.getByText('托管 · v1')).toBeVisible()
    const created = (await (await request.get(`${API}/api/skills/${skillKey}`)).json()).skill
    expect(created.managed).toBe(true)
    expect(created.writable).toBe(true)

    // edit SKILL.md in Monaco and save with sha256 conflict detection
    const editor = page.locator('.monaco-editor').first()
    await expect(editor).toBeVisible({ timeout: 25_000 })
    await editor.click()
    await page.keyboard.press('Control+A')
    await page.keyboard.type('# Demo v2\n\n第二版内容（e2e）。\n')
    const saveBtn = page.getByRole('button', { name: '保存文件' })
    await expect(saveBtn).toBeVisible({ timeout: 15_000 })
    await saveBtn.click()
    await expect
      .poll(async () => (await (await request.get(`${API}/api/skills/${skillKey}`)).json()).skill.version, { timeout: 10_000 })
      .toBe('2')
    await expect(page.getByText('托管 · v2')).toBeVisible()
    const savedFile = await (await request.get(`${API}/api/skills/${skillKey}/file`)).json()
    expect(savedFile.content).toContain('第二版内容')

    // versions table + diff against current
    await expect(page.getByText('版本历史与差异')).toBeVisible()
    const v1Row = page.locator('.qf-table tbody tr').filter({ has: page.locator('td.mono', { hasText: /^v1$/ }) }).first()
    await v1Row.getByRole('button', { name: '与当前对比' }).click()
    await expect(page.getByText('对比：v1 → v2')).toBeVisible()
    await expect(page.getByText('代码 / 内容差异')).toBeVisible()
    await expect(page.locator('.mono.max-h-\\[200px\\]').first()).toContainText('第二版内容')

    // rollback to v1 (confirmed) -> recorded as v3
    await v1Row.getByRole('button', { name: /回滚/ }).click()
    const rollbackDialog = page.locator('dialog[open]')
    await expect(rollbackDialog).toContainText(`回滚「${skillName}」到 v1？`)
    await rollbackDialog.getByRole('button', { name: '回滚', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => (await (await request.get(`${API}/api/skills/${skillKey}`)).json()).skill.version, { timeout: 10_000 })
      .toBe('3')

    // editable enable scope: bind the first role and save
    await page.getByRole('button', { name: /启用范围/ }).click()
    const scopeSection = page.locator('section', { hasText: '启用范围（按专家 / 项目）' }).first()
    await expect(scopeSection).toContainText('可编辑 · PUT /api/skills/{key}/scope')
    const firstExpert = scopeSection.locator('label', { hasText: /./ }).filter({ has: page.locator('input[type="checkbox"]') }).first()
    await firstExpert.locator('input[type="checkbox"]').check()
    await scopeSection.getByRole('button', { name: '保存启用范围' }).click()
    await expect
      .poll(async () => {
        const scope = await (await request.get(`${API}/api/skills/${skillKey}/scope`)).json()
        return scope.effective_expert_ids.length
      }, { timeout: 10_000 })
      .toBeGreaterThan(0)

    // uninstall through the confirmation dialog
    await page.getByRole('button', { name: '卸载', exact: true }).click()
    const uninstallDialog = page.locator('dialog[open]')
    await expect(uninstallDialog).toContainText(`卸载托管技能「${skillName}」？`)
    await uninstallDialog.getByRole('button', { name: '卸载', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect
      .poll(async () => (await request.get(`${API}/api/skills/${skillKey}`)).status(), { timeout: 10_000 })
      .toBe(404)
  })

  test('连接器授权 / 工具查询 / 撤销 与 扩展目录安装 / 卸载', async ({ page, request }) => {
    // a reviewed source created in an earlier spec (or create one now) drives the catalog
    const sources = (await (await request.get(`${API}/api/security/sources`)).json()).sources as any[]
    let reviewed = sources.find((s) => s.review_state === 'reviewed')
    if (!reviewed) {
      const res = await request.post(`${API}/api/security/sources`, {
        data: { name: `e2e.local/catalog-${stamp}`, kind: 'mcp', publisher: 'e2e', version: '0.1.0', review_state: 'pending', url: 'https://e2e.local/catalog' },
      })
      const source = await res.json()
      reviewed = await (await request.post(`${API}/api/security/sources/${source.id}/approve`)).json()
    }

    await page.goto('/capabilities?tab=plugins')
    await page.getByRole('button', { name: '连接器 · 扩展目录' }).click()
    await expect(page.getByRole('heading', { name: '连接器与扩展目录' })).toBeVisible()

    // connectors: authorize GitHub with a token, inspect tools, revoke
    const hub = page.locator('section[aria-label="连接器"]')
    const githubRow = hub.locator('li', { hasText: 'GitHub' }).first()
    await expect(githubRow).toContainText('未授权')
    await githubRow.getByRole('button', { name: /授权/ }).first().click()
    const authDialog = page.locator('dialog[open]')
    await expect(authDialog).toContainText('授权连接器 · GitHub')
    await authDialog.locator('#connector-token').fill('ghp_e2e_ui_token_1234567890')
    await authDialog.getByRole('button', { name: '保存授权' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(githubRow).toContainText('已授权 · 未测试')
    await expect(githubRow).toContainText('已保存凭据')
    await githubRow.getByRole('button', { name: /工具 4/ }).click()
    await expect(githubRow).toContainText('github.pr.create')
    await githubRow.getByRole('button', { name: '撤销' }).click()
    const revokeDialog = page.locator('dialog[open]')
    await expect(revokeDialog).toContainText('撤销「GitHub」的授权？')
    await revokeDialog.getByRole('button', { name: '撤销授权' }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(githubRow).toContainText('未授权')

    // extension catalog: install an MCP server from the reviewed source, then uninstall it
    const catalog = page.locator('section[aria-label="扩展目录"]')
    const catItem = catalog.locator('li', { hasText: reviewed.name }).first()
    await expect(catItem).toContainText('可安装')
    await catItem.getByRole('button', { name: '安装', exact: true }).click()
    const catDialog = page.locator('dialog[open]')
    await expect(catDialog).toContainText('从目录安装')
    await catDialog.locator('#catalog-kind').selectOption('mcp')
    await catDialog.locator('#catalog-mcp-label').fill(`cat-fake-${stamp}`)
    await catDialog.locator('#catalog-mcp-command').fill(`${pythonExe} ${fakeMcp}`)
    await catDialog.locator('#catalog-mcp-args').fill('ok')
    await catDialog.getByRole('button', { name: '安装', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    const installed = page.locator('section[aria-label="已安装扩展"]')
    const recRow = installed.locator('li', { hasText: `cat-fake-${stamp}` }).first()
    await expect(recRow).toBeVisible({ timeout: 10_000 })
    await recRow.getByRole('button', { name: '卸载' }).click()
    const uninstallCat = page.locator('dialog[open]')
    await expect(uninstallCat).toContainText(`卸载「cat-fake-${stamp}」？`)
    await uninstallCat.getByRole('button', { name: '卸载', exact: true }).click()
    await expect(page.locator('dialog[open]')).toHaveCount(0)
    await expect(installed.locator('li', { hasText: `cat-fake-${stamp}` })).toHaveCount(0)
    const servers = (await (await request.get(`${API}/api/extensions/mcp`)).json()).servers as any[]
    expect(servers.some((s) => s.label === `cat-fake-${stamp}`)).toBe(false)
  })

  test('Git 写操作界面（暂存 + 提交）与 Python pdb 调试会话界面', async ({ page, request, context }) => {
    const projectsRes = await (await request.get(`${API}/api/projects`)).json()
    const project = projectsRes.projects?.[0]
    expect(project, 'an e2e project exists from the workbench spec').toBeTruthy()
    const noteFile = `e2e-git-write-${stamp}.txt`
    fs.writeFileSync(path.join(project.path, noteFile), `written by e2e ${stamp}\n`, 'utf-8')

    await context.addInitScript((pid) => {
      localStorage.setItem('qf.projectId', String(pid))
      localStorage.setItem('qf.rightTab', 'changes')
      localStorage.setItem('qf.rightPanel', 'open')
      localStorage.setItem('qf.inspector', 'open')
    }, project.id)
    await page.goto('/workbench')
    // the workbench right panel shows the changes tab; switch to the worktree view
    const changesTab = page.getByRole('tab', { name: /代码变更/ }).first()
    if (await changesTab.count()) await changesTab.click()
    await page.getByRole('button', { name: '工作区', exact: true }).click()
    await expect(page.getByText(noteFile).first()).toBeVisible({ timeout: 15_000 })

    await page.getByRole('button', { name: '暂存全部更改' }).click()
    await expect(page.getByText('已暂存全部更改')).toBeVisible({ timeout: 15_000 })
    const commitMsg = `e2e: guarded commit ${stamp}`
    await page.getByLabel('提交说明').fill(commitMsg)
    await page.getByRole('button', { name: '提交', exact: true }).click()
    const commitDialog = page.locator('dialog[open]')
    await expect(commitDialog).toContainText('提交工作区更改？')
    await commitDialog.getByRole('button', { name: '提交', exact: true }).click()
    await expect(page.getByText('已提交')).toBeVisible({ timeout: 20_000 })
    await expect
      .poll(async () => {
        const log = await (await request.get(`${API}/api/projects/${project.id}/git/log?limit=5`)).json()
        return (log.commits as any[]).some((c) => c.subject === commitMsg)
      }, { timeout: 10_000 })
      .toBe(true)

    // Python pdb debug bridge in the devtools tab
    fs.writeFileSync(path.join(project.path, 'e2e_calc.py'), 'x = 40\ny = 2\nprint(x + y)\n', 'utf-8')
    await page.goto('/capabilities?tab=devtools')
    const debugSection = page.locator('section[aria-label="调试会话"]')
    await expect(debugSection).toBeVisible()
    await page.locator('#debug-project').selectOption(String(project.id))
    await page.locator('#debug-script').fill('e2e_calc.py')
    await debugSection.getByRole('button', { name: '启动调试' }).click()
    await expect(page.getByLabel('调试输出')).toContainText('(Pdb)', { timeout: 15_000 })
    await page.locator('#debug-command').fill('p 1 + 1')
    await debugSection.getByRole('button', { name: '发送', exact: true }).click()
    await expect(page.getByLabel('调试输出')).toContainText('2')
    await debugSection.getByRole('button', { name: '退出 pdb' }).click()
    await expect(debugSection).toContainText('已结束')
    await debugSection.getByRole('button', { name: '停止' }).click()
    await expect(debugSection.getByRole('button', { name: '启动调试' })).toBeVisible({ timeout: 10_000 })
  })
})
