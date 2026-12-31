import { localSocket } from './desktopSession'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { wsUrl } from './api'
import type { WsMessage } from './types'

export type ThemeMode = 'dark' | 'light' | 'system'
export type WsStatus = 'connecting' | 'online' | 'offline'
export type InspectorTab = 'context' | 'runs' | 'outputs'
export type GlobalDialog = 'new-project' | 'new-task' | 'new-team' | 'generate-plan' | null

/** Center multi-tab area of the workbench shell. */
export type WorkbenchTab =
  | { id: string; kind: 'chat'; title: string; taskId: number | null }
  | { id: string; kind: 'editor'; title: string; path: string | null; projectId: number }
  | { id: string; kind: 'board'; title: string }
  | { id: string; kind: 'preview'; title: string; artifactId: number | null }

/** Right-hand collapsible panel of the workbench shell. */
export type RightPanelTab = 'team' | 'plan' | 'changes' | 'review'

/** Bottom collapsible panel of the workbench shell. */
export type BottomPanelTab = 'terminal' | 'logs' | 'tests' | 'diagnostics'

/** Which workbench layout a route uses: four-zone shell for project work, classic otherwise. */
export type ShellMode = 'workbench' | 'classic'

export interface ToastItem {
  id: number
  kind: 'info' | 'success' | 'error' | 'warning'
  title: string
  description?: string
}

type WsListener = (message: WsMessage) => void

interface AppStateValue {
  themeMode: ThemeMode
  resolvedTheme: 'dark' | 'light'
  setThemeMode: (mode: ThemeMode) => void
  toggleTheme: () => void
  reduceMotion: boolean
  setReduceMotion: (value: boolean) => void
  sidebarCollapsed: boolean
  setSidebarCollapsed: (value: boolean) => void
  toggleSidebar: () => void
  inspectorOpen: boolean
  setInspectorOpen: (value: boolean) => void
  toggleInspector: () => void
  inspectorTab: InspectorTab
  setInspectorTab: (tab: InspectorTab) => void
  selectedProjectId: number | null
  setSelectedProjectId: (id: number | null) => void
  selectedTaskId: number | null
  setSelectedTaskId: (id: number | null) => void
  commandOpen: boolean
  setCommandOpen: (open: boolean) => void
  globalDialog: GlobalDialog
  openGlobalDialog: (dialog: GlobalDialog) => void
  toasts: ToastItem[]
  toast: (kind: ToastItem['kind'], title: string, description?: string) => void
  dismissToast: (id: number) => void
  wsStatus: WsStatus
  activeTaskIds: number[]
  subscribeWs: (listener: WsListener) => () => void

  // ---- phase 2: workbench shell state ----
  workbenchTabs: WorkbenchTab[]
  activeWorkbenchTabId: string
  openWorkbenchTab: (tab: WorkbenchTab) => void
  closeWorkbenchTab: (id: string) => void
  setActiveWorkbenchTab: (id: string) => void
  rightPanelOpen: boolean
  setRightPanelOpen: (open: boolean) => void
  toggleRightPanel: () => void
  rightPanelTab: RightPanelTab
  setRightPanelTab: (tab: RightPanelTab) => void
  bottomPanelOpen: boolean
  setBottomPanelOpen: (open: boolean) => void
  toggleBottomPanel: () => void
  bottomPanelTab: BottomPanelTab
  setBottomPanelTab: (tab: BottomPanelTab) => void
  bottomPanelHeight: number
  setBottomPanelHeight: (height: number) => void
  /** Which project-relative file path is focused in the editor (synced with the file tree). */
  activeFilePath: string | null
  setActiveFilePath: (path: string | null, projectId?: number | null) => void
  /** Artifact currently selected in the preview tab. */
  activeArtifactId: number | null
  setActiveArtifactId: (id: number | null) => void
  /** Last test/command run shown in the bottom "tests" tab. */
  lastCommandResult: {
    command: string
    passed: boolean
    exit_code: number | null
    output: string
    duration_ms: number
    at: string
    verified?: boolean
  } | null
  setLastCommandResult: (result: AppStateValue['lastCommandResult']) => void
  workspaceRefreshTick: number
  bumpWorkspaceRefresh: () => void
}

const AppStateContext = createContext<AppStateValue | null>(null)

function readStorage(key: string, fallback: string): string {
  try {
    return window.localStorage.getItem(key) ?? fallback
  } catch {
    return fallback
  }
}

function writeStorage(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    /* storage unavailable — keep in memory only */
  }
}

function prefersLight(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches
}

const INVALIDATION_MAP: Record<string, string[]> = {
  account_update: ['accounts', 'dashboard', 'providers'],
  provider_update: ['providers', 'accounts', 'dashboard'],
  team_update: ['teams', 'projects', 'project', 'dashboard'],
  project_update: ['projects', 'project', 'dashboard', 'project-tasks', 'tasks'],
  plan_update: ['plans', 'project-tasks', 'tasks', 'dashboard', 'projects', 'project'],
  task_update: ['tasks', 'task', 'project-tasks', 'projects', 'dashboard', 'quota-center'],
  budget_overrun: ['tasks', 'task', 'project-tasks', 'dashboard', 'quota-center'],
  task_status: ['tasks', 'task', 'project-tasks', 'projects', 'dashboard', 'artifacts'],
  artifact: ['artifacts', 'task', 'dashboard', 'project'],
  usage: ['usage-summary', 'usage-records', 'accounts', 'dashboard', 'quota-center', 'quota-detail', 'quota-snapshots'],
  // quota_update / quota_alert are published by the backend quota service (push sync,
  // manual blocks, low quota / expiring alerts). Without these keys the quota center
  // only refreshed on poll/staleTime and alerts were invisible until a manual reload.
  quota_update: ['quota-center', 'quota-detail', 'quota-snapshots', 'accounts', 'dashboard'],
  quota_alert: ['quota-center', 'quota-detail', 'accounts', 'dashboard'],
  settings_update: ['settings'],
  // capability centre + security centre: invalidated when the backend broadcasts changes
  mcp_update: ['mcp-servers', 'extensions-summary', 'devtools', 'security-overview'],
  security_update: ['security-overview', 'security-sources', 'security-events'],
  role_update: ['experts', 'teams', 'expert-categories'],
}

export function AppStateProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()

  const [themeMode, setThemeModeState] = useState<ThemeMode>(() => {
    const saved = readStorage('qf.theme', 'dark')
    return saved === 'light' || saved === 'system' ? saved : 'dark'
  })
  const [systemLight, setSystemLight] = useState(prefersLight)
  const [reduceMotion, setReduceMotionState] = useState(() => readStorage('qf.motion', 'system') === 'reduced')
  const [sidebarCollapsed, setSidebarCollapsedState] = useState(
    () => readStorage('qf.sidebar', window.innerWidth < 1320 ? 'collapsed' : 'open') === 'collapsed',
  )
  const [inspectorOpen, setInspectorOpenState] = useState(() => readStorage('qf.inspector', 'open') === 'open')
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('context')
  const [selectedProjectId, setSelectedProjectIdState] = useState<number | null>(() => {
    const raw = readStorage('qf.projectId', '')
    return raw ? Number(raw) || null : null
  })
  const [selectedTaskId, setSelectedTaskIdState] = useState<number | null>(() => {
    const raw = readStorage('qf.taskId', '')
    return raw ? Number(raw) || null : null
  })
  const [commandOpen, setCommandOpen] = useState(false)
  const [globalDialog, setGlobalDialog] = useState<GlobalDialog>(null)
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const toastSeq = useRef(0)
  const [workbenchTabs, setWorkbenchTabs] = useState<WorkbenchTab[]>([
    { id: 'chat-default', kind: 'chat', title: 'Agent 对话', taskId: null },
  ])
  const [activeWorkbenchTabId, setActiveWorkbenchTabId] = useState('chat-default')
  const tabsSeq = useRef(0)
  const [rightPanelOpen, setRightPanelOpenState] = useState(() => readStorage('qf.rightPanel', 'open') === 'open')
  const [rightPanelTab, setRightPanelTabState] = useState<RightPanelTab>(() => {
    const raw = readStorage('qf.rightTab', 'team')
    return raw === 'plan' || raw === 'changes' || raw === 'review' ? raw : 'team'
  })
  const [bottomPanelOpen, setBottomPanelOpenState] = useState(() => readStorage('qf.bottomPanel', 'closed') === 'open')
  const [bottomPanelTab, setBottomPanelTabState] = useState<BottomPanelTab>(() => {
    const raw = readStorage('qf.bottomTab', 'terminal')
    return raw === 'logs' || raw === 'tests' || raw === 'diagnostics' ? raw : 'terminal'
  })
  const [bottomPanelHeight, setBottomPanelHeightState] = useState(() => {
    const n = Number(readStorage('qf.bottomHeight', '260'))
    return Number.isFinite(n) ? Math.min(560, Math.max(140, n)) : 260
  })
  const [activeFilePath, setActiveFilePathState] = useState<string | null>(null)
  const [activeArtifactId, setActiveArtifactId] = useState<number | null>(null)
  const [lastCommandResult, setLastCommandResult] = useState<AppStateValue['lastCommandResult']>(null)
  const [workspaceRefreshTick, setWorkspaceRefreshTick] = useState(0)
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')
  const [activeTaskIds, setActiveTaskIds] = useState<number[]>([])
  const listenersRef = useRef(new Set<WsListener>())
  const pendingInvalidations = useRef<Set<string>>(new Set())
  const flushTimer = useRef<number | null>(null)

  const resolvedTheme: 'dark' | 'light' = themeMode === 'system' ? (systemLight ? 'light' : 'dark') : themeMode

  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: light)')
    const handler = (event: MediaQueryListEvent) => setSystemLight(event.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [])

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', resolvedTheme)
  }, [resolvedTheme])

  useEffect(() => {
    document.documentElement.setAttribute('data-motion', reduceMotion ? 'reduced' : 'system')
  }, [reduceMotion])

  const setThemeMode = useCallback((mode: ThemeMode) => {
    setThemeModeState(mode)
    writeStorage('qf.theme', mode)
  }, [])

  const toggleTheme = useCallback(() => {
    setThemeModeState((prev) => {
      const current: 'dark' | 'light' = prev === 'system' ? (prefersLight() ? 'light' : 'dark') : prev
      const next: ThemeMode = current === 'dark' ? 'light' : 'dark'
      writeStorage('qf.theme', next)
      return next
    })
  }, [])

  const setReduceMotion = useCallback((value: boolean) => {
    setReduceMotionState(value)
    writeStorage('qf.motion', value ? 'reduced' : 'system')
  }, [])

  const setSidebarCollapsed = useCallback((value: boolean) => {
    setSidebarCollapsedState(value)
    writeStorage('qf.sidebar', value ? 'collapsed' : 'open')
  }, [])

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsedState((prev) => {
      writeStorage('qf.sidebar', prev ? 'open' : 'collapsed')
      return !prev
    })
  }, [])

  const setInspectorOpen = useCallback((value: boolean) => {
    setInspectorOpenState(value)
    writeStorage('qf.inspector', value ? 'open' : 'closed')
  }, [])

  const toggleInspector = useCallback(() => {
    setInspectorOpenState((prev) => {
      writeStorage('qf.inspector', prev ? 'closed' : 'open')
      return !prev
    })
  }, [])

  const setSelectedProjectId = useCallback((id: number | null) => {
    setSelectedProjectIdState(id)
    writeStorage('qf.projectId', id ? String(id) : '')
  }, [])

  const setSelectedTaskId = useCallback((id: number | null) => {
    setSelectedTaskIdState(id)
    writeStorage('qf.taskId', id ? String(id) : '')
  }, [])

  const toast = useCallback((kind: ToastItem['kind'], title: string, description?: string) => {
    const id = ++toastSeq.current
    setToasts((prev) => [...prev.slice(-3), { id, kind, title, description }])
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, kind === 'error' ? 7000 : 4200)
  }, [])

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id))
  }, [])

  const openGlobalDialog = useCallback((dialog: GlobalDialog) => setGlobalDialog(dialog), [])

  const openWorkbenchTab = useCallback((tab: WorkbenchTab) => {
    setWorkbenchTabs((prev) => {
      const existing = prev.find((t) => t.id === tab.id)
      if (existing) return prev.map((t) => (t.id === tab.id ? { ...t, ...tab } : t))
      return [...prev, tab]
    })
    setActiveWorkbenchTabId(tab.id)
  }, [])

  const closeWorkbenchTab = useCallback((id: string) => {
    setWorkbenchTabs((prev) => {
      const next = prev.filter((t) => t.id !== id)
      if (next.length === 0) {
        const fallback: WorkbenchTab = { id: 'chat-default', kind: 'chat', title: 'Agent 对话', taskId: null }
        setActiveWorkbenchTabId(fallback.id)
        return [fallback]
      }
      setActiveWorkbenchTabId((current) => {
        if (current !== id) return current
        const idx = prev.findIndex((t) => t.id === id)
        const candidate = next[Math.min(idx, next.length - 1)]
        return candidate?.id ?? next[0].id
      })
      return next
    })
  }, [])

  const setActiveWorkbenchTab = useCallback((id: string) => setActiveWorkbenchTabId(id), [])

  const setRightPanelOpen = useCallback((open: boolean) => {
    setRightPanelOpenState(open)
    writeStorage('qf.rightPanel', open ? 'open' : 'closed')
  }, [])
  const toggleRightPanel = useCallback(() => {
    setRightPanelOpenState((prev) => {
      writeStorage('qf.rightPanel', prev ? 'closed' : 'open')
      return !prev
    })
  }, [])
  const setRightPanelTab = useCallback((tab: RightPanelTab) => {
    setRightPanelTabState(tab)
    writeStorage('qf.rightTab', tab)
  }, [])

  const setBottomPanelOpen = useCallback((open: boolean) => {
    setBottomPanelOpenState(open)
    writeStorage('qf.bottomPanel', open ? 'open' : 'closed')
  }, [])
  const toggleBottomPanel = useCallback(() => {
    setBottomPanelOpenState((prev) => {
      writeStorage('qf.bottomPanel', prev ? 'closed' : 'open')
      return !prev
    })
  }, [])
  const setBottomPanelTab = useCallback((tab: BottomPanelTab) => {
    setBottomPanelTabState(tab)
    writeStorage('qf.bottomTab', tab)
  }, [])
  const setBottomPanelHeight = useCallback((height: number) => {
    const clamped = Math.min(560, Math.max(140, Math.round(height)))
    setBottomPanelHeightState(clamped)
    writeStorage('qf.bottomHeight', String(clamped))
  }, [])

  // The selected project is read through a ref so the callback stays stable while
  // still resolving the current project when a caller does not pass one explicitly.
  const selectedProjectRef = useRef<number | null>(selectedProjectId)
  selectedProjectRef.current = selectedProjectId

  const setActiveFilePath = useCallback((path: string | null, projectId?: number | null) => {
    setActiveFilePathState(path)
    if (path === null) return
    const pid = projectId ?? selectedProjectRef.current ?? 0
    const id = `editor:${pid}:${path}`
    setWorkbenchTabs((prev) => {
      if (!prev.some((t) => t.id === id)) {
        return [...prev, { id, kind: 'editor', title: path, path, projectId: pid } as WorkbenchTab]
      }
      return prev.map((t) => (t.id === id ? ({ ...t, title: path, path, projectId: pid } as WorkbenchTab) : t))
    })
    setActiveWorkbenchTabId(id)
  }, [])

  const bumpWorkspaceRefresh = useCallback(() => setWorkspaceRefreshTick((n) => n + 1), [])

  const subscribeWs = useCallback((listener: WsListener) => {
    listenersRef.current.add(listener)
    return () => {
      listenersRef.current.delete(listener)
    }
  }, [])

  const scheduleInvalidation = useCallback(
    (keys: string[]) => {
      for (const key of keys) pendingInvalidations.current.add(key)
      if (flushTimer.current !== null) return
      flushTimer.current = window.setTimeout(() => {
        flushTimer.current = null
        const keysToFlush = Array.from(pendingInvalidations.current)
        pendingInvalidations.current.clear()
        for (const key of keysToFlush) {
          void queryClient.invalidateQueries({ queryKey: [key] })
        }
      }, 420)
    },
    [queryClient],
  )

  // Single WebSocket for the whole app. Messages are forwarded to subscribers immediately;
  // query invalidation is coalesced so bursts of engine events never thrash the UI.
  useEffect(() => {
    let socket: WebSocket | null = null
    let closedByUs = false
    let retryTimer: number | null = null
    let attempts = 0
    let hadOpened = false

    const connect = () => {
      if (closedByUs) return
      setWsStatus(attempts === 0 && !hadOpened ? 'connecting' : 'connecting')
      try {
        socket = localSocket(wsUrl())
      } catch {
        setWsStatus('offline')
        scheduleReconnect()
        return
      }
      socket.onopen = () => {
        attempts = 0
        setWsStatus('online')
      }
      socket.onmessage = (event) => {
        let message: WsMessage
        try {
          message = JSON.parse(event.data)
        } catch {
          return
        }
        if (!message || typeof message.type !== 'string') return
        if (message.type === 'ping') return
        if (message.type === 'quota_alert' && document.hidden && 'Notification' in window
          && Notification.permission === 'granted' && localStorage.getItem('qf.notify') === 'yes') {
          try {
            new Notification('QuotaForge', { body: '有账户额度偏低或即将重置，请查看额度中心。', tag: 'qf-quota' })
          } catch { /* Browser notification support varies. Keep processing the quota event. */ }
        }
        if (message.type === 'hello') {
          const active = message.data?.active_tasks
          if (Array.isArray(active)) setActiveTaskIds(active.map(Number))
          if (hadOpened) {
            // Reconnected: resync everything that may have changed while offline.
            Object.values(INVALIDATION_MAP).flat().forEach((key) => pendingInvalidations.current.add(key))
            scheduleInvalidation([])
          }
          hadOpened = true
          return
        }
        if (message.type === 'task_event') {
          const taskId = Number(message.data?.task_id)
          if (taskId) {
            // Keep the hello snapshot roughly accurate between status events.
            setActiveTaskIds((prev) => (prev.includes(taskId) ? prev : prev))
          }
        }
        const keys = INVALIDATION_MAP[message.type] || []
        if (keys.length) scheduleInvalidation(keys)
        listenersRef.current.forEach((listener) => {
          try {
            listener(message)
          } catch {
            /* a broken subscriber must not take down the socket */
          }
        })
      }
      socket.onerror = () => {
        try {
          socket?.close()
        } catch {
          /* ignore */
        }
      }
      socket.onclose = () => {
        if (closedByUs) return
        setWsStatus('offline')
        scheduleReconnect()
      }
    }

    const scheduleReconnect = () => {
      attempts += 1
      const delay = Math.min(10000, 700 * attempts)
      retryTimer = window.setTimeout(connect, delay)
    }

    connect()
    return () => {
      closedByUs = true
      if (retryTimer !== null) window.clearTimeout(retryTimer)
      if (flushTimer.current !== null) {
        window.clearTimeout(flushTimer.current)
        flushTimer.current = null
      }
      try {
        if (!socket) return
        if (socket.readyState === WebSocket.CONNECTING) {
          // Closing a CONNECTING socket logs a browser warning; close it as soon as it opens instead.
          socket.onopen = () => {
            try {
              socket?.close()
            } catch {
              /* ignore */
            }
          }
          socket.onmessage = null
          socket.onerror = null
          socket.onclose = null
        } else {
          socket.close()
        }
      } catch {
        /* ignore */
      }
    }
  }, [scheduleInvalidation])

  const value = useMemo<AppStateValue>(
    () => ({
      themeMode,
      resolvedTheme,
      setThemeMode,
      toggleTheme,
      reduceMotion,
      setReduceMotion,
      sidebarCollapsed,
      setSidebarCollapsed,
      toggleSidebar,
      inspectorOpen,
      setInspectorOpen,
      toggleInspector,
      inspectorTab,
      setInspectorTab,
      selectedProjectId,
      setSelectedProjectId,
      selectedTaskId,
      setSelectedTaskId,
      commandOpen,
      setCommandOpen,
      globalDialog,
      openGlobalDialog,
      toasts,
      toast,
      dismissToast,
      wsStatus,
      activeTaskIds,
      subscribeWs,
      workbenchTabs,
      activeWorkbenchTabId,
      openWorkbenchTab,
      closeWorkbenchTab,
      setActiveWorkbenchTab,
      rightPanelOpen,
      setRightPanelOpen,
      toggleRightPanel,
      rightPanelTab,
      setRightPanelTab,
      bottomPanelOpen,
      setBottomPanelOpen,
      toggleBottomPanel,
      bottomPanelTab,
      setBottomPanelTab,
      bottomPanelHeight,
      setBottomPanelHeight,
      activeFilePath,
      setActiveFilePath,
      activeArtifactId,
      setActiveArtifactId,
      lastCommandResult,
      setLastCommandResult,
      workspaceRefreshTick,
      bumpWorkspaceRefresh,
    }),
    [
      themeMode,
      resolvedTheme,
      setThemeMode,
      toggleTheme,
      reduceMotion,
      setReduceMotion,
      sidebarCollapsed,
      setSidebarCollapsed,
      toggleSidebar,
      inspectorOpen,
      setInspectorOpen,
      toggleInspector,
      inspectorTab,
      selectedProjectId,
      setSelectedProjectId,
      selectedTaskId,
      setSelectedTaskId,
      commandOpen,
      globalDialog,
      openGlobalDialog,
      toasts,
      toast,
      dismissToast,
      wsStatus,
      activeTaskIds,
      subscribeWs,
      workbenchTabs,
      activeWorkbenchTabId,
      openWorkbenchTab,
      closeWorkbenchTab,
      setActiveWorkbenchTab,
      rightPanelOpen,
      setRightPanelOpen,
      toggleRightPanel,
      rightPanelTab,
      setRightPanelTab,
      bottomPanelOpen,
      setBottomPanelOpen,
      toggleBottomPanel,
      bottomPanelTab,
      setBottomPanelTab,
      bottomPanelHeight,
      setBottomPanelHeight,
      activeFilePath,
      setActiveFilePath,
      activeArtifactId,
      setActiveArtifactId,
      lastCommandResult,
      setLastCommandResult,
      workspaceRefreshTick,
      bumpWorkspaceRefresh,
    ],
  )

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>
}

export function useAppState(): AppStateValue {
  const ctx = useContext(AppStateContext)
  if (!ctx) throw new Error('useAppState must be used inside AppStateProvider')
  return ctx
}
