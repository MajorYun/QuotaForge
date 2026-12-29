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
  task_update: ['tasks', 'task', 'project-tasks', 'projects', 'dashboard'],
  task_status: ['tasks', 'task', 'project-tasks', 'projects', 'dashboard', 'artifacts'],
  artifact: ['artifacts', 'task', 'dashboard', 'project'],
  usage: ['usage-summary', 'usage-records', 'accounts', 'dashboard'],
  settings_update: ['settings'],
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
        socket = new WebSocket(wsUrl())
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
    ],
  )

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>
}

export function useAppState(): AppStateValue {
  const ctx = useContext(AppStateContext)
  if (!ctx) throw new Error('useAppState must be used inside AppStateProvider')
  return ctx
}
