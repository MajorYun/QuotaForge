import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

test('工作台与全局项目入口共享弹窗，导入后保留选中仓库', async ({ page }) => {
  const cwd = mkdtempSync(path.join(os.tmpdir(), 'quotaforge-e2e-ws', 'import-'))
  const git = (...args: string[]) => execFileSync('git', args, { cwd, encoding: 'utf8' }).trim()
  git('init', '-b', 'main')
  writeFileSync(path.join(cwd, 'README.md'), 'QF 验收')
  git('add', 'README.md')
  git('-c', 'user.name=QF', '-c', 'user.email=qf@localhost', 'commit', '-m', 'fixture')
  const head = git('rev-parse', 'HEAD')
  await page.goto('/workbench')
  const left = page.getByTestId('left-workbench')
  const dialog = page.locator('dialog[open]')
  await left.locator('button').first().click()
  await left.getByRole('button', { name: '添加本地项目' }).click()
  await expect(dialog).toHaveCount(1)
  await dialog.getByRole('button', { name: '选择文件夹' }).click()
  await expect(dialog).toContainText('当前是 Web 预览')
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toHaveCount(0)
  await page.locator('a[href="/projects"]').first().click()
  await page.getByRole('button', { name: '添加本地项目' }).first().click()
  await dialog.getByRole('button', { name: /导入已有 Git 仓库/ }).click()
  await dialog.locator('#project-path').fill(cwd)
  await dialog.locator('#project-name').fill(path.basename(cwd))
  await dialog.getByRole('button', { name: '导入本地仓库' }).click()
  await expect(dialog).toHaveCount(0)
  for (const route of ['team', 'providers', 'tasks', 'collab', 'artifacts', 'security']) {
    await page.locator('a[href="/workbench"]').first().click()
    await expect(left).toContainText(path.basename(cwd))
    await page.locator('a[href="/' + route + '"]').first().click()
    await expect(page).toHaveURL(new RegExp('/' + route))
    if (route === 'tasks') {
      await expect(page.locator('select[aria-label="按项目筛选"] option:checked')).toContainText(path.basename(cwd))
    }
  }
  await page.locator('a[href="/providers"]').first().click()
  const accounts = page.getByRole('navigation', { name: '账户与用量' })
  for (const [label, route] of [['余额与重置', 'quota'], ['用量历史', 'usage'], ['账户与模型', 'providers']]) {
    const tab = accounts.getByRole('link', { name: label })
    await tab.click()
    await expect(tab).toHaveAttribute('aria-current', 'page')
    await expect(page).toHaveURL(new RegExp('/' + route))
    if (route === 'tasks') {
      await expect(page.locator('select[aria-label="按项目筛选"] option:checked')).toContainText(path.basename(cwd))
    }
  }
  await page.locator('a[href="/workbench"]').first().click()
  const stages = page.getByRole('navigation', { name: '项目阶段' })
  await stages.getByText('计划与设置').click()
  await page.getByRole('tab', { name: '项目设置' }).click()
  await expect(page.getByRole('heading', { name: '项目规则' })).toBeVisible()
  await expect(page.getByText(cwd, { exact: true }).first()).toBeVisible()
  await stages.getByText('成果与验收').click()
  await page.getByRole('link', { name: '审批与交付' }).click()
  await expect(page).toHaveURL(/\/delivery/)
  await page.getByRole('link', { name: '成果与版本' }).click()
  await expect(page).toHaveURL(/\/artifacts/)
  await page.goto('/extensions')
  await expect(page).toHaveURL(/capabilities.*tab=plugins/)
  await page.goto('/')
  await expect(page.getByText('模型用量与额度')).toHaveCount(0)
  await page.getByRole('button', { name: '继续开发' }).click()
  await expect(left).toContainText(path.basename(cwd))
  expect(git('rev-parse', 'HEAD')).toBe(head)
  expect(git('status', '--porcelain')).toBe('')
})

test('添加项目对话框提供 GitHub 导入入口并明确未连接状态', async ({ page }) => {
  await page.goto('/projects')
  const trigger = page.getByRole('button', { name: '添加本地项目' }).first()
  await trigger.click()
  const dialog = page.locator('dialog[open]')
  await expect(dialog).toHaveCount(1)
  await dialog.getByRole('button', { name: /从 GitHub 导入/ }).click()
  await expect(dialog.getByText('GitHub 仓库', { exact: true })).toBeVisible()
  await expect(dialog.getByText('无法读取 GitHub 账号')).toBeVisible()
  await expect(dialog.getByText('完成 GitHub 授权后返回刷新')).toBeVisible()
  await expect(dialog.getByRole('button', { name: '导入 GitHub 仓库' })).toBeVisible()
  // 回到本地导入仍保持原有入口与按钮
  await dialog.getByRole('button', { name: /导入已有 Git 仓库/ }).click()
  await expect(dialog.getByRole('button', { name: '导入本地仓库' })).toBeVisible()
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toHaveCount(0)
})
