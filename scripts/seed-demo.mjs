#!/usr/bin/env node
/**
 * Seed an isolated QuotaForge backend with a real, reproducible demo workspace.
 * Usage: node scripts/seed-demo.mjs [apiBase]
 * Requires a backend started with QF_DATA_DIR / QF_WORKSPACE_DIR pointing at throwaway dirs.
 */
const API = (process.argv[2] || 'http://127.0.0.1:8765').replace(/\/$/, '')

async function api(method, path, body) {
  const res = await fetch(API + path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  const text = await res.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!res.ok) throw new Error(`${method} ${path} -> ${res.status} ${text}`)
  return data
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function waitFor(fn, label, timeoutMs = 90000, intervalMs = 600) {
  const start = Date.now()
  while (Date.now() - start < timeoutMs) {
    const value = await fn()
    if (value) return value
    await sleep(intervalMs)
  }
  throw new Error(`Timed out waiting for ${label}`)
}

async function main() {
  const { accounts } = await api('GET', '/api/accounts')
  const { providers } = await api('GET', '/api/providers')
  const mockAccount = accounts.find((a) => a.is_mock)
  const mockProvider = providers.find((p) => p.is_mock)
  if (!mockAccount || !mockProvider) throw new Error('Seed data is missing the mock provider/account')

  // 1) team
  let { teams } = await api('GET', '/api/teams')
  let team = teams[0]
  if (!team) {
    team = await api('POST', '/api/teams', {
      name: '桌面交付组',
      description: '负责 QuotaForge 桌面端的规划、设计、实现、测试与审计。',
      account_id: mockAccount.id,
      bindings: [],
    })
    console.log('created team', team.id, team.name)
  }

  // 2) extra accounts to exercise resource categories (all remain unverified/unknown unless quota is manual)
  const ensureAccount = async (kind, payload) => {
    const provider = providers.find((p) => p.kind === kind)
    const existing = accounts.find((a) => a.label === payload.label)
    if (existing) return existing
    const created = await api('POST', '/api/accounts', { provider_id: provider.id, ...payload })
    console.log('created account', created.id, created.label)
    return created
  }
  await ensureAccount('codex', { label: 'ChatGPT 团队订阅', auth_mode: 'chatgpt_login', quota_type: 'subscription_credits', quota_unit: 'credits', max_concurrency: 2 })
  await ensureAccount('workbuddy', { label: 'WorkBuddy 主账号', auth_mode: 'cli_login', quota_type: 'credits', quota_unit: 'credits', quota_limit: 500, quota_used_manual: 120, max_concurrency: 2 })
  await ensureAccount('openai_compatible', { label: '团队 API 网关', auth_mode: 'none', quota_type: 'api_billing', quota_unit: 'usd', quota_limit: 25, quota_used_manual: 0, max_concurrency: 2 })

  // 3) project (new git repo inside QF_WORKSPACE_DIR)
  let { projects } = await api('GET', '/api/projects')
  let project = projects.find((p) => p.name === 'QuotaForge Desktop')
  if (!project) {
    project = await api('POST', '/api/projects', {
      name: 'QuotaForge Desktop',
      path: 'quotaforge-showcase',
      description: '本地优先的 AI 团队协作桌面端示例仓库，用于验证从规划到合并的完整交付链路。',
      source: 'new',
      team_id: team.id,
      code_dir: 'src',
      art_dir: 'assets',
    })
    console.log('created project', project.id, project.path)
  }
  if (project.team_id !== team.id) {
    await api('PATCH', `/api/projects/${project.id}`, { team_id: team.id })
  }

  // 4) generate a plan when the project has no tasks yet
  let { tasks } = await api('GET', `/api/projects/${project.id}/tasks`)
  if (!tasks.length) {
    const plan = await api('POST', `/api/projects/${project.id}/plans`, {
      team_id: team.id,
      requirement: [
        '为 QuotaForge 桌面端完成一轮可验收的界面与交付规范：',
        '1. 编写桌面端设计规范文档，说明深色与浅色主题的字体、间距、圆角与状态色，产出 docs/design-guidelines.md；',
        '2. 绘制一套品牌应用图标与界面插画资源，输出 assets/brand-mark.svg；',
        '3. 在 src/ 下实现一个桌面端状态栏组件，显示工作目录、Git 分支、后端连接与运行中任务；',
        '4. 在 tests/ 下补齐对应的单元测试，验证状态归一化与异常展示逻辑；',
        '5. 对实现进行一次代码审计并记录结论，产出 docs/review-notes.md。',
      ].join('\n'),
    })
    console.log('generated plan', plan.id, 'tasks', plan.tasks.map((t) => `${t.id}:${t.role_hint}:${t.title}`).join(' | '))
    const confirmed = await api('POST', `/api/plans/${plan.id}/confirm`)
    console.log('confirmed plan', confirmed.id, confirmed.status)
    await sleep(400)
  }

  // 5) wait for all tasks to reach awaiting_approval (mock engine runs fast)
  const settled = await waitFor(async () => {
    const res = await api('GET', `/api/projects/${project.id}/tasks`)
    const waiting = res.tasks.filter((t) => ['pending', 'running', 'auditing', 'rework'].includes(t.status))
    if (waiting.length === 0) return res.tasks
    return null
  }, 'tasks to settle')
  console.log('settled tasks:')
  for (const t of settled) console.log(`  T-${t.id} [${t.status}] ${t.role_hint} — ${t.title}`)

  // 6) approve every task except the last one (leave one awaiting_approval for the approval flow)
  const approvable = settled.filter((t) => t.status === 'awaiting_approval')
  const keepAwaiting = approvable.slice(-1)[0]
  for (const t of approvable) {
    if (t.id === keepAwaiting?.id) continue
    try {
      await api('POST', `/api/tasks/${t.id}/approve`, { note: '演示数据：审阅 diff 与测试结果后批准合并' })
      console.log(`approved T-${t.id}`)
    } catch (err) {
      console.log(`approve failed T-${t.id}:`, err.message)
    }
  }

  // 7) manual usage entries for real (non-simulated) units
  const finalAccounts = (await api('GET', '/api/accounts')).accounts
  const wb = finalAccounts.find((a) => a.label === 'WorkBuddy 主账号')
  const apiGateway = finalAccounts.find((a) => a.label === '团队 API 网关')
  const { records } = await api('GET', '/api/usage/records?limit=500')
  if (wb && !records.some((r) => r.note === '演示：从官方控制台抄录积分')) {
    await api('POST', '/api/usage/records', {
      account_id: wb.id,
      project_id: project.id,
      credits: 35,
      unit: 'credits',
      tokens_in: 3200,
      tokens_out: 1400,
      note: '演示：从官方控制台抄录积分',
    })
  }
  if (apiGateway && !records.some((r) => r.note === '演示：OpenAI 兼容接口按量计费')) {
    await api('POST', '/api/usage/records', {
      account_id: apiGateway.id,
      project_id: project.id,
      credits: 0,
      cost_usd: 1.26,
      tokens_in: 18400,
      tokens_out: 5200,
      unit: 'usd',
      note: '演示：OpenAI 兼容接口按量计费',
    })
  }

  const finalTasks = (await api('GET', `/api/projects/${project.id}/tasks`)).tasks
  const { artifacts } = await api('GET', `/api/projects/${project.id}/artifacts`)
  console.log('DONE', JSON.stringify({ projectId: project.id, teamId: team.id, tasks: finalTasks.map((t) => ({ id: t.id, status: t.status })), artifacts: artifacts.length }))
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
