import { test, expect } from '@playwright/test'

async function assertNoHorizontalOverflow(page: import('@playwright/test').Page) {
  const metrics = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }))
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1)
}

test('最小视口下对话框限高滚动、操作区可达、键盘陷阱与焦点恢复', async ({ page }) => {
  await page.setViewportSize({ width: 1080, height: 680 })
  await page.goto('/projects')
  const trigger = page.getByRole('button', { name: '添加本地项目' }).first()
  await trigger.click()
  const dialog = page.locator('dialog[open]')
  await expect(dialog).toHaveCount(1)

  const viewport = page.viewportSize()!
  const box = await dialog.boundingBox()
  const footer = dialog.locator('.dialog-foot')
  const footBox = await footer.boundingBox()
  expect(box).not.toBeNull()
  expect(footBox).not.toBeNull()
  expect(box!.y).toBeGreaterThanOrEqual(0)
  expect(box!.y + box!.height).toBeLessThanOrEqual(viewport.height + 1)
  expect(footBox!.y + footBox!.height).toBeLessThanOrEqual(viewport.height + 1)

  const confirm = dialog.getByRole('button', { name: /导入本地仓库|导入 GitHub 仓库/ })
  await expect(confirm).toBeVisible()
  for (const button of await footer.getByRole('button').all()) {
    const buttonBox = await button.boundingBox()
    expect(buttonBox).not.toBeNull()
    expect(buttonBox!.x).toBeGreaterThanOrEqual(box!.x - 1)
    expect(buttonBox!.x + buttonBox!.width).toBeLessThanOrEqual(box!.x + box!.width + 1)
  }

  // Tab keeps focus inside the modal dialog.
  for (let i = 0; i < 10; i += 1) {
    await page.keyboard.press('Tab')
    const inside = await dialog.evaluate((el) => el.contains(document.activeElement))
    expect(inside).toBe(true)
  }

  // Escape closes and focus returns to the trigger button.
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

test('最小视口与主要导航切换无横向溢出，连接器入口可操作', async ({ page }) => {
  await page.setViewportSize({ width: 1080, height: 680 })
  for (const route of ['/', '/projects', '/tasks', '/team', '/capabilities?tab=plugins']) {
    await page.goto(route)
    await page.waitForLoadState('networkidle')
    await assertNoHorizontalOverflow(page)
  }
  await expect(page.getByText('连接器（凭据授权 · 真实连接测试 · 工具定义）')).toBeVisible()
  await page.goto('/projects')
  await expect(page.getByRole('button', { name: '添加本地项目' }).first()).toBeVisible()
  await assertNoHorizontalOverflow(page)
})
