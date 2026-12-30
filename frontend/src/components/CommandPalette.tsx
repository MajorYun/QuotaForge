import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Blocks,
  Boxes,
  Cable,
  CornerDownLeft,
  FilePlus2,
  FolderKanban,
  FolderPlus,
  Gauge,
  LayoutDashboard,
  MessagesSquare,
  Moon,
  PackageCheck,
  PanelLeft,
  PanelRight,
  Puzzle,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  SquareCheckBig,
  Sun,
  UserPlus,
  UsersRound,
  type LucideIcon,
} from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../lib/store'
import { useAllArtifacts, useProjects, useTasks, useTeams } from '../lib/queries'

interface CommandItem {
  id: string
  group: string
  label: string
  hint?: string
  icon: LucideIcon
  keywords?: string
  run: () => void
}

export function CommandPalette() {
  const {
    commandOpen,
    setCommandOpen,
    setSelectedProjectId,
    selectedProjectId,
    setSelectedTaskId,
    setInspectorOpen,
    toggleSidebar,
    toggleInspector,
    resolvedTheme,
    toggleTheme,
    openGlobalDialog,
  } = useAppState()
  const navigate = useNavigate()
  const { data: projects = [] } = useProjects()
  const { data: tasks = [] } = useTasks()
  const { data: teams = [] } = useTeams()
  const { data: artifacts = [] } = useAllArtifacts()

  const dialogRef = useRef<HTMLDialogElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (commandOpen) {
      setQuery('')
      setActive(0)
      if (!dialog.open) {
        try {
          dialog.showModal()
        } catch {
          dialog.setAttribute('open', '')
        }
      }
      window.setTimeout(() => inputRef.current?.focus(), 20)
    } else if (dialog.open) {
      dialog.close()
    }
  }, [commandOpen])

  const close = () => setCommandOpen(false)

  const items = useMemo<CommandItem[]>(() => {
    const list: CommandItem[] = []
    const go = (to: string) => () => {
      // Split query string so routes under a <Route path> still match (react-router navigate('/capabilities?tab=x') resolves relative).
      const [pathname, search] = to.split('?')
      navigate({ pathname, search: search ? `?${search}` : '' })
      close()
    }
    const nav: Array<[string, string, LucideIcon, string]> = [
      ['四区工作台', '/workbench', MessagesSquare, 'workbench agent terminal editor 工作台 对话 终端 编辑器'],
      ['控制中心', '/', LayoutDashboard, 'dashboard home 首页'],
      ['项目工作台', '/projects', FolderKanban, 'project 项目'],
      ['任务列表 / 看板 / 依赖图', '/tasks', SquareCheckBig, 'task board dag 任务'],
      ['实时协作台', '/collab', MessagesSquare, 'collab session 协作 会话'],
      ['成果中心', '/artifacts', Boxes, 'artifact diff 成果'],
      ['AI 团队', '/team', UsersRound, 'team role agent 团队 角色 智能体'],
      ['平台与账号', '/providers', Cable, 'provider account 平台 账号 模型'],
      ['统一额度中心', '/quota', Gauge, 'quota credit codex workbuddy 额度 积分 窗口'],
      ['用量与资源', '/usage', Gauge, 'usage quota 用量 额度'],
      ['插件与连接器', '/capabilities?tab=plugins', Puzzle, 'mcp skills connector extension 扩展 技能 连接器'],
      ['能力中心 · 专家管理', '/capabilities?tab=experts', Blocks, 'capability experts skills plugins devtools 能力中心 专家 技能 插件 开发工具'],
      ['能力中心 · 开发工具', '/capabilities?tab=devtools', Blocks, 'capability devtools 开发工具 能力矩阵'],
      ['安全中心', '/security', ShieldCheck, 'security audit trusted source permission 安全 审计 可信来源 权限'],
      ['交付中心', '/delivery', PackageCheck, 'delivery approve merge artifact 交付 审批 合并'],
      ['设置', '/settings', Settings, 'settings 设置'],
    ]
    for (const [label, to, icon, keywords] of nav) {
      list.push({ id: `nav:${to}`, group: '导航', label, icon, keywords, run: go(to) })
    }

    const project = projects.find((p) => p.id === selectedProjectId) ?? null
    list.push(
      {
        id: 'action:new-project',
        group: '操作',
        label: '添加本地项目…',
        hint: '导入或新建 Git 仓库',
        icon: FolderPlus,
        keywords: 'new project add 新建 项目',
        run: () => {
          close()
          openGlobalDialog('new-project')
        },
      },
      {
        id: 'action:new-task',
        group: '操作',
        label: '新建任务…',
        hint: project ? `到 ${project.name}` : '先选择本地项目',
        icon: FilePlus2,
        keywords: 'new task create 新建 任务',
        run: () => {
          close()
          openGlobalDialog('new-task')
        },
      },
      {
        id: 'action:new-team',
        group: '操作',
        label: '新建 AI 团队…',
        icon: UserPlus,
        keywords: 'new team 新建 团队',
        run: () => {
          close()
          openGlobalDialog('new-team')
        },
      },
      {
        id: 'action:plan',
        group: '操作',
        label: '为目标生成任务计划…',
        hint: project ? project.name : '需要先选择项目',
        icon: Sparkles,
        keywords: 'plan generate 规划 计划',
        run: () => {
          close()
          if (project) {
            setSelectedProjectId(project.id)
            navigate('/projects?plan=1')
          }
        },
      },
      {
        id: 'action:theme',
        group: '操作',
        label: resolvedTheme === 'dark' ? '切换到浅色主题' : '切换到深色主题',
        icon: resolvedTheme === 'dark' ? Sun : Moon,
        keywords: 'theme dark light toggle 主题 深浅色',
        run: () => {
          toggleTheme()
          close()
        },
      },
      {
        id: 'action:sidebar',
        group: '操作',
        label: '折叠 / 展开左侧栏',
        hint: 'Ctrl+B',
        icon: PanelLeft,
        keywords: 'sidebar toggle 侧栏',
        run: () => {
          toggleSidebar()
          close()
        },
      },
      {
        id: 'action:inspector',
        group: '操作',
        label: '收起 / 展开右侧检查器',
        hint: 'Ctrl+Shift+I',
        icon: PanelRight,
        keywords: 'inspector panel 检查器 侧栏',
        run: () => {
          toggleInspector()
          close()
        },
      },
    )

    for (const p of projects) {
      list.push({
        id: `project:${p.id}`,
        group: '项目',
        label: p.name,
        hint: `${p.base_branch} · ${p.path}`,
        icon: FolderKanban,
        keywords: `${p.description} ${p.path} ${p.team_name || ''}`,
        run: () => {
          setSelectedProjectId(p.id)
          navigate('/projects')
          close()
        },
      })
    }

    for (const t of tasks) {
      list.push({
        id: `task:${t.id}`,
        group: '任务',
        label: `T-${t.id} · ${t.title}`,
        hint: `${t.project_name || ''} · ${t.role_name || t.role_hint || '未分配'}`,
        icon: SquareCheckBig,
        keywords: `${t.description} ${t.goal} ${t.status} ${t.role_name || ''}`,
        run: () => {
          setSelectedProjectId(t.project_id)
          setSelectedTaskId(t.id)
          setInspectorOpen(true)
          navigate('/collab')
          close()
        },
      })
    }

    for (const team of teams) {
      for (const role of team.roles || []) {
        list.push({
          id: `role:${role.id}`,
          group: '角色',
          label: `${role.name} · ${team.name}`,
          hint: role.bound ? `${role.provider_name} / ${role.model_key}` : '未绑定模型',
          icon: UsersRound,
          keywords: `${role.title} ${role.description} ${role.template_key}`,
          run: () => {
            navigate(`/team?role=${role.id}`)
            close()
          },
        })
      }
    }

    for (const artifact of artifacts.slice(0, 60)) {
      list.push({
        id: `artifact:${artifact.id}`,
        group: '成果',
        label: artifact.path,
        hint: artifact.project_name || `项目 #${artifact.project_id}`,
        icon: Boxes,
        keywords: `${artifact.kind} ${artifact.task_title || ''}`,
        run: () => {
          navigate(`/artifacts?artifact=${artifact.id}`)
          close()
        },
      })
    }
    return list
  }, [
    projects,
    tasks,
    teams,
    artifacts,
    selectedProjectId,
    resolvedTheme,
    navigate,
    openGlobalDialog,
    setSelectedProjectId,
    setSelectedTaskId,
    setInspectorOpen,
    toggleSidebar,
    toggleInspector,
    toggleTheme,
    setCommandOpen,
  ])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return items.filter((i) => i.group === '导航' || i.group === '操作')
    return items
      .map((item) => {
        const haystack = `${item.label} ${item.hint || ''} ${item.keywords || ''} ${item.group}`.toLowerCase()
        const idx = haystack.indexOf(q)
        return { item, score: idx === -1 ? 999 : idx }
      })
      .filter((x) => x.score < 999)
      .sort((a, b) => a.score - b.score)
      .slice(0, 36)
      .map((x) => x.item)
  }, [items, query])

  useEffect(() => {
    setActive(0)
  }, [query])

  const grouped = useMemo(() => {
    const map = new Map<string, CommandItem[]>()
    for (const item of filtered) {
      if (!map.has(item.group)) map.set(item.group, [])
      ;(map.get(item.group) as CommandItem[]).push(item)
    }
    return Array.from(map.entries())
  }, [filtered])

  const flat = useMemo(() => grouped.flatMap(([, list]) => list), [grouped])
  const activeItem = flat[active]

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((prev) => (flat.length ? (prev + 1) % flat.length : 0))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((prev) => (flat.length ? (prev - 1 + flat.length) % flat.length : 0))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      activeItem?.run()
    }
  }

  let runningIndex = -1

  return (
    <dialog
      ref={dialogRef}
      className="qf-dialog max-w-[580px] overflow-hidden !rounded-[10px]"
      aria-label="命令面板"
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
      onClick={(event) => {
        if (event.target === dialogRef.current) close()
      }}
    >
      {commandOpen && (
        <div className="flex max-h-[72vh] flex-col" onKeyDown={handleKeyDown}>
          <div className="flex h-[46px] shrink-0 items-center gap-2.5 border-b border-border px-3.5">
            <Search size={15} className="shrink-0 text-text-faint" />
            <input
              ref={inputRef}
              className="h-full min-w-0 flex-1 border-0 bg-transparent text-[13px] text-text outline-none placeholder:text-text-faint"
              placeholder="搜索页面、项目、任务、角色、成果，或输入命令…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="搜索或输入命令"
              aria-controls="command-results"
              autoComplete="off"
              spellCheck={false}
            />
            <kbd className="kbd">Esc</kbd>
          </div>
          <div id="command-results" className="scroll-area min-h-[120px] flex-1 px-2 py-2" role="listbox" aria-label="命令结果">
            {flat.length === 0 ? (
              <div className="px-4 py-10 text-center text-[12.5px] text-text-muted">
                没有找到与「{query}」匹配的项目、任务或命令。
                <div className="mt-1 text-[11.5px] text-text-faint">试试项目名称、任务编号（如 T-3）或“主题”。</div>
              </div>
            ) : (
              grouped.map(([group, list]) => (
                <div key={group} className="mb-1">
                  <div className="eyebrow px-2 pb-1 pt-2">{group}</div>
                  {list.map((item) => {
                    runningIndex += 1
                    const index = runningIndex
                    const Icon = item.icon
                    const isActive = index === active
                    return (
                      <button
                        key={item.id}
                        type="button"
                        role="option"
                        aria-selected={isActive}
                        onMouseMove={() => setActive(index)}
                        onClick={() => item.run()}
                        className={clsx(
                          'flex w-full items-center gap-2.5 rounded-[6px] px-2 py-1.5 text-left text-[12.5px] transition-colors',
                          isActive ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover',
                        )}
                      >
                        <Icon size={14} className={clsx('shrink-0', isActive ? 'text-accent-strong' : 'text-text-faint')} />
                        <span className="min-w-0 flex-1 truncate">{item.label}</span>
                        {item.hint && <span className="hidden max-w-[220px] shrink-0 truncate text-[11px] text-text-faint sm:inline">{item.hint}</span>}
                        {isActive && <CornerDownLeft size={12} className="shrink-0 text-text-faint" />}
                      </button>
                    )
                  })}
                </div>
              ))
            )}
          </div>
          <div className="flex h-8 shrink-0 items-center gap-4 border-t border-border px-3.5 text-[10.5px] text-text-faint">
            <span className="flex items-center gap-1">
              <kbd className="kbd">↑</kbd>
              <kbd className="kbd">↓</kbd>
              选择
            </span>
            <span className="flex items-center gap-1">
              <kbd className="kbd">Enter</kbd>
              打开
            </span>
            <span className="flex items-center gap-1">
              <kbd className="kbd">Esc</kbd>
              关闭
            </span>
            <span className="ml-auto flex items-center gap-1.5">
              <span className="h-1.5 w-1.5 rounded-full bg-success" />
              实时索引 {tasks.length} 个任务
            </span>
          </div>
        </div>
      )}
    </dialog>
  )
}
