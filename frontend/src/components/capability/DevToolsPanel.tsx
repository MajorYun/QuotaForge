import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Activity,
  Bug,
  Cable,
  FileCode2,
  FolderTree,
  GitBranch,
  Hammer,
  PlayCircle,
  ScrollText,
  Search,
  Server,
  Terminal,
  Wrench,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useDevtools, useExtensionsSummary, useMcpServers } from '../../lib/queries'
import { formatClock, formatNumber } from '../../lib/format'
import { toolStateMeta } from '../../lib/capabilityUtils'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock } from '../ui/primitives'
import { NeedBackendBanner, StateBadge } from './common'
import { DebugSection } from './DebugSection'
import type { DevToolRow, TaskEvent, TaskRun } from '../../lib/types'
import { useNavigate } from 'react-router-dom'

const TOOL_ICONS: Record<string, LucideIcon> = {
  file_tree: FolderTree,
  editor: FileCode2,
  terminal: Terminal,
  search: Search,
  diff: GitBranch,
  git: GitBranch,
  worktree: GitBranch,
  build: Hammer,
  debug: Bug,
  tests: PlayCircle,
  logs: ScrollText,
}

export function DevToolsPanel() {
  const navigate = useNavigate()
  const { selectedTaskId, setInspectorOpen, wsStatus } = useAppState()
  const devtoolsQuery = useDevtools()
  const summaryQuery = useExtensionsSummary()
  const mcpQuery = useMcpServers()

  const contextTaskId = selectedTaskId
  const taskQuery = useQuery({
    queryKey: ['devtools-task', contextTaskId],
    queryFn: () => api.task(contextTaskId as number),
    enabled: contextTaskId !== null,
    staleTime: 5000,
  })
  const recentEventsQuery = useQuery({
    queryKey: ['devtools-events', contextTaskId],
    queryFn: () => api.taskEvents(contextTaskId as number, 0, 300),
    enabled: contextTaskId !== null,
    staleTime: 5000,
  })

  const tools = devtoolsQuery.data?.tools ?? []
  const mcp = devtoolsQuery.data?.mcp
  const recent = devtoolsQuery.data?.recent_tool_events ?? []
  const summary = summaryQuery.data
  const servers = mcpQuery.data?.servers ?? []

  const task = taskQuery.data
  const events: TaskEvent[] = recentEventsQuery.data?.events ?? []
  const toolEvents = events.filter((e) => e.type === 'tool')
  const testEvents = events.filter((e) => e.type === 'test_result')
  const usageEvents = events.filter((e) => e.type === 'usage')
  const runs: TaskRun[] = task?.runs ?? []

  return (
    <div className="min-h-0">
      <div className="mx-auto max-w-[1140px] space-y-4 p-4">
        {wsStatus === 'offline' && (
          <NeedBackendBanner title="与本地后端的连接已中断" tone="danger">
            界面保留上次读取的工具能力与任务数据，恢复连接后会自动同步；断线期间不展示新的统计结果。
          </NeedBackendBanner>
        )}
        {/* capability matrix */}
        <section className="space-y-2">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h2 className="text-[13.5px] font-semibold tracking-[-0.01em] text-text">开发工具能力矩阵</h2>
              <p className="mt-0.5 text-[11.5px] text-text-muted">
                来自后端 <span className="mono">/api/devtools</span>：只展示真实可用的能力，只读与未实现的能力如实标注。
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              {summary && (
                <>
                  <StateBadge tone={summary.mcp.state === 'available' ? 'success' : 'neutral'} icon={Server}>
                    MCP {summary.mcp.state === 'available' ? '可用' : summary.mcp.state}
                  </StateBadge>
                  <StateBadge tone={summary.skills.state === 'available' ? 'success' : 'neutral'}>
                    Skills 只读
                  </StateBadge>
                </>
              )}
              <span className="text-[11px] text-text-faint">MCP 已连接 {mcp?.connected ?? 0}</span>
            </div>
          </div>

          {devtoolsQuery.isLoading ? (
            <LoadingBlock label="正在读取开发工具能力矩阵…" rows={4} />
          ) : devtoolsQuery.isError ? (
            <ErrorState compact title="读取能力矩阵失败" message={errorMessage(devtoolsQuery.error)} onRetry={() => void devtoolsQuery.refetch()} />
          ) : (
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {tools.map((tool) => (
                <ToolCard
                  key={tool.key}
                  tool={tool}
                  onOpen={() => navigate('/workbench')}
                />
              ))}
            </div>
          )}
          {tools.some((t) => t.state === 'unavailable') && (
            <NeedBackendBanner title="部分开发工具尚未实现">
              {tools
                .filter((t) => t.state === 'unavailable')
                .map((t) => t.label)
                .join('、')}
              ：后端没有对应接口（如调试器 /debug）。前端不显示可点击的假入口。
            </NeedBackendBanner>
          )}
        </section>

        {/* MCP / skills loaded per task */}
        <section className="grid gap-3 lg:grid-cols-2">
          <div className="rounded-[8px] border border-border bg-bg-elev">
            <div className="flex items-center gap-2 border-b border-border px-3 py-2">
              <Cable size={13} className="text-text-faint" />
              <span className="text-[12px] font-medium text-text">本次调用能力（按任务加载）</span>
              {contextTaskId !== null && (
                <button type="button" className="btn btn-xs ml-auto" onClick={() => navigate('/collab')}>
                  查看协作台
                </button>
              )}
            </div>
            <div className="space-y-2 p-3 text-[12px]">
              {contextTaskId === null ? (
                <div className="rounded-[6px] border border-dashed border-border px-3 py-3 text-text-muted">
                  尚未选择任务：在协作台或工作台选中一个任务后，这里会展示该任务实际加载的 MCP 服务器、Skills、工具调用与用量。
                </div>
              ) : taskQuery.isLoading ? (
                <InlineLoading label="读取任务上下文…" />
              ) : taskQuery.isError ? (
                <ErrorState compact title="读取任务失败" message={errorMessage(taskQuery.error)} onRetry={() => void taskQuery.refetch()} />
              ) : task ? (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="mono text-[11px] text-text-faint">T-{task.id}</span>
                    <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-text">{task.title}</span>
                    <StateBadge tone="info">角色：{task.role_name ?? task.role_hint ?? '未分配'}</StateBadge>
                  </div>
                  <div className="grid gap-1.5">
                    <AttributeRow label="允许工具（allowed_tools）" value={task.role_id ? `来自角色配置（角色 #${task.role_id}）` : '任务未绑定角色'} />
                    <AttributeRow label="MCP 服务器" value={servers.length === 0 ? '本机未注册 MCP 服务器' : `${servers.filter((s) => s.status === 'connected' && s.enabled).length} 个已连接 / ${servers.length} 个已注册`} />
                    <AttributeRow label="Skill 包" value="后端无任务级 Skill 加载接口（仅只读清单）" />
                    <AttributeRow label="分支 / 工作区" value={`${task.branch ?? '—'} · ${task.worktree_path ?? '未创建隔离工作区'}`} mono />
                  </div>
                  <div className="rounded-[6px] border border-dashed border-border px-2.5 py-2 text-[11.5px] leading-relaxed text-text-faint">
                    按任务加载 Skills 与展示资源消耗的完整后端接口尚未实现；上面展示的是任务记录中真实存在的角色、MCP 绑定与分支信息。
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="button"
                      className="btn btn-xs"
                      onClick={() => {
                        setInspectorOpen(true)
                        navigate('/collab')
                      }}
                    >
                      在协作台查看完整上下文
                    </button>
                  </div>
                </>
              ) : null}
            </div>
          </div>

          <div className="rounded-[8px] border border-border bg-bg-elev">
            <div className="flex items-center gap-2 border-b border-border px-3 py-2">
              <Activity size={13} className="text-text-faint" />
              <span className="text-[12px] font-medium text-text">资源消耗与测试结果</span>
              {runs.length > 0 && <span className="ml-auto text-[11px] text-text-faint">{runs.length} 次运行</span>}
            </div>
            <div className="space-y-2 p-3 text-[12px]">
              {contextTaskId === null ? (
                <div className="rounded-[6px] border border-dashed border-border px-3 py-3 text-text-muted">
                  选择任务后展示每次运行的 token / 积分消耗与测试命令退出码。
                </div>
              ) : taskQuery.isLoading || recentEventsQuery.isLoading ? (
                <InlineLoading label="读取运行记录…" />
              ) : (
                <>
                  {runs.length === 0 ? (
                    <div className="text-[11.5px] text-text-faint">该任务尚未运行，暂无用量与测试结果。</div>
                  ) : (
                    <div className="overflow-hidden rounded-[6px] border border-border">
                      <table className="qf-table">
                        <thead>
                          <tr>
                            <th>尝试</th>
                            <th>状态</th>
                            <th>tokens</th>
                            <th>积分</th>
                            <th>成本</th>
                            <th>测试</th>
                          </tr>
                        </thead>
                        <tbody>
                          {runs.map((run) => {
                            const usage = run.usage || {}
                            const tests = run.tests || {}
                            const cmd = tests.commands?.[0]
                            return (
                              <tr key={run.id}>
                                <td className="mono">{run.attempt}</td>
                                <td>
                                  <StateBadge tone={run.status === 'done' ? 'success' : run.status === 'failed' ? 'danger' : 'info'}>
                                    {run.status}
                                  </StateBadge>
                                </td>
                                <td className="mono tnum">
                                  {formatNumber(usage.tokens_in ?? 0)} / {formatNumber(usage.tokens_out ?? 0)}
                                  {usage.is_estimated && <span className="ml-1 text-[10px] text-mock">估算</span>}
                                </td>
                                <td className="mono tnum">{usage.credits ?? '—'}</td>
                                <td className="mono tnum">{usage.cost_usd != null ? `$${usage.cost_usd.toFixed(4)}` : '—'}</td>
                                <td>
                                  {tests.passed === undefined ? (
                                    <span className="text-text-faint">未运行</span>
                                  ) : tests.passed ? (
                                    <StateBadge tone="success">通过</StateBadge>
                                  ) : (
                                    <StateBadge tone="danger">失败</StateBadge>
                                  )}
                                  {cmd && (
                                    <span className="mono ml-1 text-[10.5px] text-text-faint" title={cmd.command}>
                                      exit {cmd.exit_code ?? '—'}
                                    </span>
                                  )}
                                </td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {usageEvents.length > 0 && (
                    <div className="text-[11px] text-text-faint">已记录 {usageEvents.length} 条用量事件（实时流）。</div>
                  )}
                </>
              )}
            </div>
          </div>
        </section>

        {/* actual tool calls for the current task */}
        <section className="rounded-[8px] border border-border bg-bg-elev">
          <div className="flex items-center gap-2 border-b border-border px-3 py-2">
            <Wrench size={13} className="text-text-faint" />
            <span className="text-[12px] font-medium text-text">本次调用工具（Agent 工作台真实事件）</span>
            <span className="ml-auto text-[11px] text-text-faint">
              {contextTaskId !== null ? `当前任务 ${toolEvents.length} 次工具调用 · ${testEvents.length} 条测试结果` : '完整事件流在四区工作台'}
            </span>
          </div>
          {contextTaskId !== null && taskEventsFor(events).length > 0 ? (
            <div className="max-h-[280px] overflow-auto p-2">
              <ul className="space-y-1">
                {taskEventsFor(events).map((event) => (
                  <li key={event.id} className="flex items-start gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-1.5">
                    <EventTypeBadge type={event.type} />
                    <div className="min-w-0 flex-1">
                      <div className="text-[12px] leading-relaxed text-text break-words">{event.message}</div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[10.5px] text-text-faint">
                        <span>{formatClock(event.ts)}</span>
                        {[event.payload?.exit_code, event.payload?.tool, event.payload?.name, event.payload?.command]
                          .filter((v) => v !== undefined && v !== null && v !== '')
                          .map((v, i) => (
                            <span key={i} className="mono truncate">
                              {String(v)}
                            </span>
                          ))}
                        {event.level === 'error' && <span className="text-danger">错误</span>}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ) : recent.length > 0 ? (
            <div className="p-2">
              <div className="mb-1.5 px-1 text-[11px] text-text-faint">最近工具事件（跨任务，来自 /api/devtools）</div>
              <ul className="space-y-1">
                {recent.map((e) => (
                  <li key={e.id} className="flex items-start gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-1.5">
                    <StateBadge tone="info">{e.type}</StateBadge>
                    <div className="min-w-0 flex-1 text-[12px] leading-relaxed text-text break-words">{e.message}</div>
                    <span className="mono shrink-0 text-[10.5px] text-text-faint">{e.task_id ? `T-${e.task_id}` : '—'}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <EmptyState
              icon={<Wrench size={18} />}
              title={contextTaskId === null ? '选择一个任务查看工具调用' : '该任务还没有工具调用事件'}
              description="工具调用、退出码、测试结果与用量来自任务事件流；无需虚构数据。"
              className="!py-8"
            />
          )}
        </section>

        {devtoolsQuery.data?.recent_tool_events && contextTaskId === null && recent.length === 0 && (
          <p className="text-[11.5px] text-text-faint">后端暂无最近工具事件（TaskEvent 中 type=tool 的记录为空）。</p>
        )}

        <DebugSection />
      </div>
    </div>
  )
}

function taskEventsFor(events: TaskEvent[]): TaskEvent[] {
  return events.filter((e) => e.type === 'tool' || e.type === 'test_result')
}

function EventTypeBadge({ type }: { type: string }) {
  return (
    <StateBadge tone={type === 'tool' ? 'info' : type === 'test_result' ? 'violet' : 'neutral'}>
      {type === 'tool' ? '工具' : type === 'test_result' ? '测试' : type}
    </StateBadge>
  )
}

function AttributeRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-start gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-1.5">
      <span className="w-[160px] shrink-0 text-[11px] text-text-faint">{label}</span>
      <span className={clsx('min-w-0 break-all text-[12px] text-text', mono && 'mono text-[11.5px]')}>{value}</span>
    </div>
  )
}

function ToolCard({ tool, onOpen }: { tool: DevToolRow; onOpen: (endpoint: string) => void }) {
  const meta = toolStateMeta(tool.state)
  const Icon = TOOL_ICONS[tool.key] ?? Wrench
  const clickable = tool.state === 'available' || tool.state === 'readonly' || tool.state === 'guarded'
  return (
    <div
      className={clsx(
        'rounded-[8px] border px-3 py-2.5',
        tool.state === 'unavailable' ? 'border-dashed border-border-strong bg-bg' : 'border-border bg-bg-elev',
      )}
    >
      <div className="flex items-center gap-2">
        <Icon size={14} className={tool.state === 'unavailable' ? 'text-text-faint' : 'text-accent-strong'} />
        <span className="text-[12.5px] font-medium text-text">{tool.label}</span>
        <StateBadge tone={meta.tone} className="ml-auto">
          {meta.label}
        </StateBadge>
      </div>
      <div className="mt-1.5 text-[11.5px] leading-relaxed text-text-muted">{tool.note || meta.hint}</div>
      <div className="mt-1.5 flex items-center gap-2">
        {tool.endpoint ? (
          <span className="mono truncate text-[10.5px] text-text-faint" title={tool.endpoint}>
            {tool.endpoint}
          </span>
        ) : (
          <span className="text-[10.5px] text-text-faint">{tool.state === 'unavailable' ? '需要后端接口' : '无独立接口'}</span>
        )}
        {clickable && (
          <button type="button" className="btn btn-xs ml-auto" onClick={() => onOpen(tool.endpoint ?? '')}>
            打开工作台
          </button>
        )}
      </div>
    </div>
  )
}
