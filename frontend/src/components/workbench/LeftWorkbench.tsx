import { useMemo, useState } from 'react'
import { NavLink } from 'react-router-dom'
import {
  Activity,
  Boxes,
  Cable,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileImage,
  FileText,
  Folder,
  FolderKanban,
  FolderOpen,
  FolderPlus,
  Gauge,
  History,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Puzzle,
  Send,
  Settings,
  SquareCheckBig,
  UsersRound,
  type LucideIcon,
} from 'lucide-react'
import clsx from 'clsx'
import { useAppState } from '../../lib/store'
import { useProjectArtifacts, useProjects, useTasks } from '../../lib/queries'
import { taskActiveStatus } from '../../lib/taskUtils'
import { TASK_STATUS_META } from '../../lib/status'
import { formatRelative } from '../../lib/format'
import type { Artifact } from '../../lib/types'
import { isProbablyBinary } from './useArtifactContent'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  end?: boolean
}

const WORKSPACE_NAV: NavItem[] = [
  { to: '/', label: '控制中心', icon: LayoutDashboard, end: true },
  { to: '/workbench', label: '工作台', icon: FolderKanban },
  { to: '/projects', label: '项目管理', icon: FolderOpen },
  { to: '/team', label: 'AI 团队', icon: UsersRound },
  { to: '/providers', label: '平台与账号', icon: Cable },
  { to: '/tasks', label: '任务', icon: SquareCheckBig },
  { to: '/collab', label: '协作台', icon: Activity },
  { to: '/artifacts', label: '成果中心', icon: Boxes },
  { to: '/quota', label: '额度中心', icon: Gauge },
  { to: '/extensions', label: '扩展中心', icon: Puzzle },
  { to: '/delivery', label: '交付中心', icon: Send },
]

interface FileNode {
  name: string
  path: string
  children: Map<string, FileNode>
  file?: Artifact
}

function buildFileTree(artifacts: Artifact[]): FileNode[] {
  const roots = new Map<string, FileNode>()
  for (const artifact of artifacts) {
    const parts = artifact.path.replace(/\\/g, '/').split('/').filter(Boolean)
    let level = roots
    let prefix = ''
    parts.forEach((part, index) => {
      prefix = prefix ? `${prefix}/${part}` : part
      let node = level.get(part)
      if (!node) {
        node = { name: part, path: prefix, children: new Map() }
        level.set(part, node)
      }
      if (index === parts.length - 1) node.file = artifact
      level = node.children
    })
  }
  const toArray = (map: Map<string, FileNode>): FileNode[] =>
    Array.from(map.values())
      .sort((a, b) => (!!a.file === !!b.file ? a.name.localeCompare(b.name) : a.file ? 1 : -1))
      .map((n) => ({ ...n, children: n.children }))
  return toArray(roots)
}

function TreeRow({
  node,
  depth,
  activePath,
  onOpen,
}: {
  node: FileNode
  depth: number
  activePath: string | null
  onOpen: (path: string) => void
}) {
  const [open, setOpen] = useState(depth < 1)
  const isDir = node.children.size > 0
  const isActive = node.file && node.path === activePath
  const Icon = node.file ? (isProbablyBinary(node.path) ? FileImage : /\.(md|txt)$/i.test(node.path) ? FileText : FileCode2) : open ? FolderOpen : Folder
  return (
    <div>
      <button
        type="button"
        onClick={() => (isDir ? setOpen((v) => !v) : onOpen(node.path))}
        className={clsx(
          'flex h-[26px] w-full items-center gap-1.5 rounded-[5px] pr-1.5 text-left text-[12px] transition-colors',
          isActive ? 'bg-bg-active text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
        )}
        style={{ paddingLeft: 6 + depth * 12 }}
        title={node.path}
      >
        {isDir ? (
          open ? <ChevronDown size={11} className="shrink-0 text-text-faint" /> : <ChevronRight size={11} className="shrink-0 text-text-faint" />
        ) : (
          <span className="w-[11px] shrink-0" />
        )}
        <Icon size={12} className={clsx('shrink-0', isActive ? 'text-accent-strong' : 'text-text-faint')} />
        <span className="min-w-0 flex-1 truncate">{node.name}</span>
      </button>
      {isDir && open && (
        <div className="space-y-0.5">
          {Array.from(node.children.values()).map((child) => (
            <TreeRow key={child.path} node={child} depth={depth + 1} activePath={activePath} onOpen={onOpen} />
          ))}
        </div>
      )}
    </div>
  )
}

export function LeftWorkbench() {
  const {
    sidebarCollapsed,
    toggleSidebar,
    selectedProjectId,
    setSelectedProjectId,
    selectedTaskId,
    setSelectedTaskId,
    activeFilePath,
    setActiveFilePath,
    openWorkbenchTab,
    openGlobalDialog,
    wsStatus,
  } = useAppState()
  const { data: projects = [] } = useProjects()
  const { data: tasks = [] } = useTasks()
  const { data: artifacts = [] } = useProjectArtifacts(selectedProjectId)
  const [projectPickerOpen, setProjectPickerOpen] = useState(false)

  const project = projects.find((p) => p.id === selectedProjectId) ?? null
  const activeIds = useMemo(() => new Set(tasks.filter((t) => taskActiveStatus(t.status)).map((t) => t.project_id)), [tasks])

  // Sessions = tasks of the selected project, most recently updated first; limited for long lists.
  const sessions = useMemo(
    () =>
      tasks
        .filter((t) => selectedProjectId === null || t.project_id === selectedProjectId)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
        .slice(0, 40),
    [tasks, selectedProjectId],
  )
  const projectTasks = useMemo(
    () =>
      tasks
        .filter((t) => selectedProjectId === null || t.project_id === selectedProjectId)
        .sort((a, b) => a.order_index - b.order_index || a.id - b.id)
        .slice(0, 60),
    [tasks, selectedProjectId],
  )
  const tree = useMemo(() => buildFileTree(artifacts), [artifacts])

  const openEditor = (path: string) => {
    setActiveFilePath(path, selectedProjectId)
  }

  const renderLink = (item: NavItem) => {
    const Icon = item.icon
    return (
      <NavLink
        key={item.to}
        to={item.to}
        end={item.end}
        title={sidebarCollapsed ? item.label : undefined}
        className={({ isActive }) =>
          clsx(
            'group relative flex h-[28px] items-center gap-2.5 rounded-[6px] text-[12.5px] font-medium transition-colors duration-150',
            sidebarCollapsed ? 'justify-center px-0' : 'px-2.5',
            isActive ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
          )
        }
      >
        {({ isActive }) => (
          <>
            {isActive && <span className="absolute left-0 top-1/2 h-[13px] w-[2px] -translate-y-1/2 rounded-r bg-accent" />}
            <Icon size={15} strokeWidth={1.85} className={clsx('shrink-0', isActive ? 'text-accent-strong' : 'text-text-faint group-hover:text-text-muted')} />
            {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
            {!sidebarCollapsed && item.to === '/collab' && wsStatus === 'online' && (
              <span className="ml-auto h-[5px] w-[5px] rounded-full bg-success opacity-80" aria-label="实时连接在线" />
            )}
          </>
        )}
      </NavLink>
    )
  }

  if (sidebarCollapsed) {
    return (
      <aside className="flex w-[54px] shrink-0 flex-col items-center border-r border-border bg-bg-elev py-2" aria-label="工作台导航">
        <nav className="flex flex-col items-center gap-0.5">
          {WORKSPACE_NAV.map((item) => {
            const Icon = item.icon
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                title={item.label}
                className={({ isActive }) =>
                  clsx(
                    'flex h-8 w-8 items-center justify-center rounded-[6px] transition-colors',
                    isActive ? 'bg-accent-soft text-accent-strong' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                  )
                }
              >
                <Icon size={15} strokeWidth={1.85} />
              </NavLink>
            )
          })}
        </nav>
        <div className="mt-auto flex flex-col items-center gap-1 border-t border-border pt-2">
          <NavLink to="/settings" title="设置" className={({ isActive }) => clsx('flex h-8 w-8 items-center justify-center rounded-[6px]', isActive ? 'bg-accent-soft text-accent-strong' : 'text-text-muted hover:bg-bg-hover hover:text-text')}>
            <Settings size={15} strokeWidth={1.85} />
          </NavLink>
          <button type="button" className="btn btn-icon h-8 w-8" onClick={toggleSidebar} aria-label="展开侧栏" title="展开侧栏 (Ctrl+B)">
            <PanelLeftOpen size={15} />
          </button>
        </div>
      </aside>
    )
  }

  return (
    <aside className="flex w-[248px] shrink-0 flex-col border-r border-border bg-bg-elev" aria-label="工作台导航" data-testid="left-workbench">
      {/* project switcher */}
      <div className="shrink-0 border-b border-border p-2">
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-[6px] border border-border bg-bg px-2 py-1.5 text-left transition-colors hover:border-border-strong"
          onClick={() => setProjectPickerOpen((v) => !v)}
          aria-expanded={projectPickerOpen}
          title={project ? `${project.name} · ${project.path}` : '选择项目'}
        >
          <FolderKanban size={14} className="shrink-0 text-accent-strong" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[12px] font-medium text-text">{project?.name ?? '选择项目'}</span>
            <span className="block truncate text-[10.5px] text-text-faint">{project ? `${project.base_branch} · ${project.counts?.tasks_total ?? 0} 任务` : '尚未选择本地项目'}</span>
          </span>
          <ChevronDown size={12} className={clsx('shrink-0 text-text-faint transition-transform', projectPickerOpen && 'rotate-180')} />
        </button>
        {projectPickerOpen && (
          <div className="mt-1.5 rounded-[6px] border border-border bg-bg p-1">
            {projects.length === 0 ? (
              <button
                type="button"
                onClick={() => {
                  setProjectPickerOpen(false)
                  openGlobalDialog('new-project')
                }}
                className="flex w-full items-center gap-1.5 rounded-[5px] px-2 py-1.5 text-[12px] text-text-muted hover:bg-bg-hover"
              >
                <FolderPlus size={13} />
                还没有项目，点击添加
              </button>
            ) : (
              <div className="max-h-[200px] space-y-0.5 overflow-auto">
                {projects.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => {
                      setSelectedProjectId(p.id)
                      setProjectPickerOpen(false)
                    }}
                    className={clsx(
                      'flex w-full items-center gap-1.5 rounded-[5px] px-2 py-1.5 text-left text-[12px]',
                      p.id === selectedProjectId ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                    )}
                  >
                    <span className={clsx('h-[5px] w-[5px] shrink-0 rounded-full', activeIds.has(p.id) ? 'bg-accent' : 'bg-text-faint opacity-50')} />
                    <span className="min-w-0 flex-1 truncate">{p.name}</span>
                  </button>
                ))}
              </div>
            )}
            <div className="mt-1 border-t border-border pt-1">
              <button
                type="button"
                onClick={() => {
                  setProjectPickerOpen(false)
                  openGlobalDialog('new-project')
                }}
                className="flex w-full items-center gap-1.5 rounded-[5px] px-2 py-1.5 text-[11.5px] text-text-faint hover:bg-bg-hover hover:text-text"
              >
                <Plus size={12} />
                添加本地项目
              </button>
            </div>
          </div>
        )}
      </div>

      <nav className="scroll-area min-h-0 flex-1 overflow-y-auto px-1.5 py-1.5">
        {/* main navigation */}
        <div className="space-y-0.5">{WORKSPACE_NAV.map(renderLink)}</div>

        {/* file tree */}
        <div className="mt-3">
          <div className="mb-1 flex items-center justify-between px-1.5">
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">文件树 · 项目成果</span>
            <span className="mono text-[10px] text-text-faint">{artifacts.length}</span>
          </div>
          {selectedProjectId === null ? (
            <div className="px-2 py-1 text-[11px] text-text-faint">选择项目后显示文件</div>
          ) : tree.length === 0 ? (
            <div className="px-2 py-1 text-[11px] leading-relaxed text-text-faint">
              还没有成果文件。后端没有任意工作区文件列表接口，这里显示的是项目成果中的文件。
            </div>
          ) : (
            <div className="space-y-0.5">
              {tree.slice(0, 40).map((node) => (
                <TreeRow key={node.path} node={node} depth={0} activePath={activeFilePath} onOpen={openEditor} />
              ))}
            </div>
          )}
        </div>

        {/* session history */}
        <div className="mt-3">
          <div className="mb-1 flex items-center gap-1.5 px-1.5">
            <History size={11} className="text-text-faint" />
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">会话历史</span>
            <span className="mono ml-auto text-[10px] text-text-faint">{sessions.length}</span>
          </div>
          {sessions.length === 0 ? (
            <div className="px-2 py-1 text-[11px] text-text-faint">暂无会话（任务即会话）</div>
          ) : (
            <div className="space-y-0.5">
              {sessions.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => {
                    setSelectedTaskId(t.id)
                    openWorkbenchTab({ id: `chat-task-${t.id}`, kind: 'chat', title: `对话 · T-${t.id}`, taskId: t.id })
                  }}
                  className={clsx(
                    'flex w-full items-center gap-1.5 rounded-[5px] px-1.5 py-1 text-left text-[11.5px] transition-colors',
                    selectedTaskId === t.id ? 'bg-bg-active text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                  )}
                  title={`T-${t.id} · ${t.title}`}
                >
                  <span className={clsx('h-[5px] w-[5px] shrink-0 rounded-full', taskActiveStatus(t.status) ? 'bg-accent animate-pulse-dot' : TASK_STATUS_META[t.status]?.tone === 'success' ? 'bg-success' : TASK_STATUS_META[t.status]?.tone === 'danger' ? 'bg-danger' : 'bg-text-faint opacity-60')} />
                  <span className="mono shrink-0 text-[10px] text-text-faint">T-{t.id}</span>
                  <span className="min-w-0 flex-1 truncate">{t.title}</span>
                  <span className="shrink-0 text-[10px] text-text-faint">{formatRelative(t.updated_at)}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* task list */}
        <div className="mt-3 pb-2">
          <div className="mb-1 flex items-center gap-1.5 px-1.5">
            <SquareCheckBig size={11} className="text-text-faint" />
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.1em] text-text-faint">任务列表</span>
            <span className="mono ml-auto text-[10px] text-text-faint">{projectTasks.length}</span>
          </div>
          {projectTasks.length === 0 ? (
            <div className="px-2 py-1 text-[11px] text-text-faint">暂无任务</div>
          ) : (
            <div className="space-y-0.5">
              {projectTasks.map((t) => {
                const meta = TASK_STATUS_META[t.status]
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setSelectedTaskId(t.id)}
                    onDoubleClick={() => {
                      setSelectedTaskId(t.id)
                      openWorkbenchTab({ id: `chat-task-${t.id}`, kind: 'chat', title: `对话 · T-${t.id}`, taskId: t.id })
                    }}
                    className={clsx(
                      'flex w-full items-center gap-1.5 rounded-[5px] px-1.5 py-1 text-left text-[11.5px] transition-colors',
                      selectedTaskId === t.id ? 'bg-bg-active text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
                    )}
                    title={`T-${t.id} · ${t.title} · ${meta?.label ?? t.status}`}
                  >
                    <span className={clsx('h-[5px] w-[5px] shrink-0 rounded-full', meta?.tone === 'accent' ? 'bg-accent' : meta?.tone === 'success' ? 'bg-success' : meta?.tone === 'warn' ? 'bg-warn' : meta?.tone === 'danger' ? 'bg-danger' : meta?.tone === 'info' ? 'bg-info' : 'bg-text-faint opacity-60', meta?.active && 'animate-pulse-dot')} />
                    <span className="mono shrink-0 text-[10px] text-text-faint">T-{t.id}</span>
                    <span className="min-w-0 flex-1 truncate">{t.title}</span>
                    <span className="shrink-0 text-[10px] text-text-faint">{meta?.label ?? t.status}</span>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      </nav>

      <div className="flex shrink-0 items-center justify-between border-t border-border px-1.5 py-1.5">
        <NavLink
          to="/settings"
          className={({ isActive }) =>
            clsx(
              'flex h-[26px] items-center gap-2 rounded-[6px] px-2 text-[12px] font-medium transition-colors',
              isActive ? 'bg-accent-soft text-text' : 'text-text-muted hover:bg-bg-hover hover:text-text',
            )
          }
        >
          <Settings size={14} strokeWidth={1.85} className="text-text-faint" />
          设置
        </NavLink>
        <button type="button" onClick={toggleSidebar} className="btn btn-icon h-[26px] w-[26px]" title="折叠侧栏 (Ctrl+B)" aria-label="折叠侧栏">
          <PanelLeftClose size={14} />
        </button>
      </div>
    </aside>
  )
}
