import { expect, test } from '@playwright/test'
import os from 'node:os'
import path from 'node:path'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'

test('DeepSeek 预设、自定义端点、凭据、模型与撤销（本机 HTTP）', async ({ page }) => {
  const fake = 'sk-qf-test-placeholder-1234567890'
  let checks = 0
  const repo = path.join(os.tmpdir(), 'quotaforge-e2e-ws', 'ds-' + Date.now())
  const stages: string[] = []
  const server = createServer(async (req, res) => {
    if (req.url === '/chat/completions' && req.headers.authorization === 'Bearer ' + fake) {
      let raw = ''
      for await (const chunk of req) raw += chunk.toString()
      const body = JSON.parse(raw)
      const steps = body.messages.filter((m: any) => m.role === 'tool').length
      let delta: any
      if (body.tools && steps < 2) {
        const name = steps === 0 ? 'write_file' : 'verify'
        const args = { path: 'src/fixture.py', ...(steps ? {} : { content: 'def ready(): return True\n' }) }
        delta = { tool_calls: [{ index: 0, id: 'op' + steps, type: 'function',
          function: { name, arguments: JSON.stringify(args) } }] }
        stages.push(name)
      } else if (body.tools) {
        delta = { content: '本地验证完成' }
        stages.push('complete')
      } else if (body.messages[1].content.includes('生成开发任务计划')) {
        delta = { content: JSON.stringify({summary:'本地计划', tasks:[{
          title:'实现本地校验', role_key:'developer', description:'实现 ready 函数', goal:'返回 True',
          acceptance_criteria:['通过编译'], depends_on:[], allowed_paths:['src/'], deliverables:['src/fixture.py'],
          verify_commands:['python -m py_compile src/fixture.py'], max_retries:0, priority:5, budget_limit:10,
        }]}) }
        stages.push('plan')
      } else {
        delta = { content: JSON.stringify({ verdict:'pass', summary:'本地审计夹具通过', issues:[] }) }
        stages.push('review')
      }
      res.writeHead(200, {'content-type':'text/event-stream'})
      const data = { choices:[{ index:0, delta, finish_reason:delta.tool_calls ? 'tool_calls' : 'stop' }],
        usage:{ prompt_tokens:100, completion_tokens:20 } }
      res.end('data: ' + JSON.stringify(data) + '\n\ndata: [DONE]\n\n')
      return
    }
    if (req.url !== '/models' || req.headers.authorization !== 'Bearer ' + fake) {
      res.writeHead(401).end()
      return
    }
    checks++
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify({ data: [{ id: 'fixture/flash' }] }))
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    const addr = server.address()
    if (!addr || typeof addr === 'string') throw Error('fixture startup')
    await page.goto('/providers')
    const dlg = page.locator('dialog[open]')
    await page.getByRole('button', { name: '添加平台', exact: true }).first().click()
    await dlg.getByText('使用 DeepSeek 官方预设').click()
    await expect(dlg.locator('#prov-cfg-base_url')).toHaveValue('https://api.deepseek.com')
    await dlg.locator('#prov-cfg-base_url').fill('http://127.0.0.1:' + addr.port)
    await dlg.locator('#prov-name').fill('local-deepseek')
    await dlg.locator('#prov-display').fill('DeepSeek Fixture')
    await dlg.getByText(/授权此平台按任务/).click()
    await dlg.getByRole('button', { name: '添加平台' }).click()
    const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'DeepSeek Fixture' }) })
    await panel.getByRole('button', { name: '新增账号' }).click()
    await dlg.locator('#acc-label').fill('Local Fixture')
    await expect(dlg.locator('#acc-credential')).toHaveAttribute('type', 'password')
    await dlg.locator('#acc-credential').fill(fake)
    await dlg.getByRole('button', { name: '添加账号' }).click()
    await expect(panel.getByText('Local Fixture').first()).toBeVisible()
    await panel.getByRole('button', { name: '检查连接' }).last().click()
    await expect.poll(() => checks).toBeGreaterThan(0)
    await panel.getByRole('button', { name: '手动添加模型' }).click()
    await dlg.locator('#model-key').fill('fixture/custom')
    await dlg.getByRole('button', { name: '添加模型' }).click()
    await expect(dlg).toHaveCount(0)
    await panel.getByRole('button', { name: '刷新模型' }).click()
    await expect.poll(() => checks).toBeGreaterThan(1)
    const result = await page.request.get('/api/providers')
    const providers = (await result.json()).providers
    const ds = providers.find((p: any) => p.name === 'local-deepseek')
    expect(ds.models.map((m: any) => m.model_key)).toEqual(expect.arrayContaining(['fixture/custom', 'fixture/flash']))
    expect(JSON.stringify(providers)).not.toContain(fake)
    await page.goto('/team')
    await page.getByRole('button', { name:/新建.*团队/ }).first().click()
    await dlg.locator('#team-name').fill('Mixed Fixture')
    for (const role of ['技术总监', '开发工程师', '代码审计员']) {
      const select = dlg.getByLabel(role + '模型')
      const opt = select.locator('option').filter({hasText:'fixture/custom'}).first()
      await select.selectOption(await opt.getAttribute('value') as string)
    }
    await dlg.getByRole('button',{name:'创建团队'}).click()
    await expect(dlg).toHaveCount(0)
    await page.goto('/projects')
    await page.getByRole('button',{name:'添加本地项目'}).first().click()
    await dlg.getByRole('button',{name:/新建空项目/}).click()
    await dlg.locator('#project-path').fill(repo)
    await dlg.locator('#project-name').fill('DS fixture')
    const team = dlg.locator('#project-team option').filter({hasText:'Mixed Fixture'})
    await dlg.locator('#project-team').selectOption(await team.getAttribute('value') as string)
    const created = page.waitForResponse(r => r.url().endsWith('/api/projects') && r.request().method() === 'POST')
    await dlg.getByRole('button',{name:'创建并初始化项目'}).click()
    const project = await (await created).json()
    await expect(page.getByRole('heading',{name:'DS fixture'})).toBeVisible()
    await page.getByRole('button',{name:'生成任务计划'}).click()
    await dlg.locator('#plan-requirement').fill('实现 ready 并检查语法')
    await dlg.getByRole('button',{name:'生成计划草稿'}).click()
    await expect(page.getByText('实现本地校验').first()).toBeVisible()
    await page.getByRole('button',{name:'确认并开始执行'}).click()
    await dlg.getByRole('button',{name:'确认并开始执行'}).click()
    const task = async () => (await (await page.request.get('/api/projects/' + project.id + '/tasks')).json()).tasks[0]
    await expect.poll(async () => (await task()).status,{timeout:35000}).toBe('awaiting_approval')
    expect(stages).toEqual(['plan','write_file','verify','complete','review'])
    const diff = await page.request.get('/api/tasks/' + (await task()).id + '/diff')
    expect(await diff.text()).toContain('def ready()')
    await page.goto('/delivery')
    await page.getByRole('button',{name:'批准', exact:true}).first().click()
    await expect.poll(async () => (await task()).status).toBe('done')
    expect(readFileSync(path.join(repo, 'src/fixture.py'),'utf8')).toContain('def ready()')
    await page.goto('/providers')
    await panel.getByRole('button', { name: '编辑', exact: true }).last().click()
    await expect(dlg.locator('#acc-credential')).toHaveValue('')
    page.once('dialog', d => d.accept())
    await dlg.getByText('移除本机密钥').click()
    await expect(dlg).toHaveCount(0)
    const accounts = (await (await page.request.get('/api/accounts')).json()).accounts
    expect(accounts.find((a: any) => a.label === 'Local Fixture').has_credential).toBe(false)
    expect(JSON.stringify(accounts)).not.toContain(fake)
  } finally {
    server.close()
  }
})
