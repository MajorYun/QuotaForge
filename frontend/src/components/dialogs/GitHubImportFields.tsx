import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { RefreshCw, Search, ShieldAlert } from 'lucide-react'
import clsx from 'clsx'
import { ApiError, api, errorMessage } from '../../lib/api'
import { githubErrorHint, visibilityLabel } from '../../lib/githubImport'
import type { GitHubAccount, GitHubRepositoryItem } from '../../lib/types'
import { ErrorState, InlineLoading } from '../ui/primitives'

export interface GitHubRepoSelection {
  repositoryId: number
  fullName: string
  defaultBranch: string
  visibility: string
}

interface Props {
  selected: GitHubRepoSelection | null
  onSelect: (repo: GitHubRepoSelection | null) => void
  disabled?: boolean
}

/**
 * GitHub repository picker (P1-06): identity -> organization -> paginated search -> select.
 * Every state is explicit: not connected, loading, partial failure, empty, rate limited.
 */
export function GitHubImportFields({ selected, onSelect, disabled = false }: Props) {
  const [account, setAccount] = useState<GitHubAccount | null>(null)
  const [accountLoading, setAccountLoading] = useState(true)
  const [accountError, setAccountError] = useState<string | null>(null)
  const [accountCode, setAccountCode] = useState<string | undefined>(undefined)
  const [owner, setOwner] = useState('')
  const [q, setQ] = useState('')
  const [applied, setApplied] = useState({ q: '', owner: '' })
  const [items, setItems] = useState<GitHubRepositoryItem[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [partial, setPartial] = useState<string | null>(null)
  const [searchScope, setSearchScope] = useState('not_applied')
  const [observedAt, setObservedAt] = useState('')
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)
  const [listErrorCode, setListErrorCode] = useState<string | undefined>(undefined)
  const seq = useRef(0)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const fetchRepos = useCallback(
    async (opts: { cursor?: string | null; q: string; owner: string; append: boolean }) => {
      const my = ++seq.current
      setListLoading(true)
      if (!opts.append) {
        setListError(null)
        setListErrorCode(undefined)
      }
      try {
        const res = await api.githubRepositories({
          cursor: opts.cursor || undefined,
          q: opts.q || undefined,
          owner: opts.owner || undefined,
        })
        if (!alive.current || my !== seq.current) return
        setItems((prev) => {
          if (!opts.append) return res.items
          const seen = new Set(prev.map((item) => item.repositoryId))
          return [...prev, ...res.items.filter((item) => !seen.has(item.repositoryId))]
        })
        setNextCursor(res.nextCursor)
        setPartial(res.partial && res.error ? res.error.message : null)
        setSearchScope(res.searchScope)
        setObservedAt(res.observedAt)
        setApplied({ q: opts.q, owner: opts.owner })
      } catch (err) {
        if (!alive.current || my !== seq.current) return
        const message = errorMessage(err)
        if (opts.append) {
          setPartial(message)
        } else {
          setItems([])
          setNextCursor(null)
          setListError(message)
          setListErrorCode(err instanceof ApiError ? err.code : undefined)
        }
      } finally {
        if (alive.current && my === seq.current) setListLoading(false)
      }
    },
    [],
  )

  const loadAccount = useCallback(async () => {
    setAccountLoading(true)
    setAccountError(null)
    setAccountCode(undefined)
    try {
      const data = await api.githubAccount()
      if (!alive.current) return
      setAccount(data)
      void fetchRepos({ q: '', owner: '', append: false })
    } catch (err) {
      if (!alive.current) return
      setAccount(null)
      setAccountCode(err instanceof ApiError ? err.code : undefined)
      setAccountError(errorMessage(err))
    } finally {
      if (alive.current) setAccountLoading(false)
    }
  }, [fetchRepos])

  useEffect(() => {
    void loadAccount()
  }, [loadAccount])

  const applyQuery = (nextOwner: string, nextQ: string) => {
    void fetchRepos({ q: nextQ.trim(), owner: nextOwner, append: false })
  }

  const loadMore = () => {
    if (!nextCursor) return
    void fetchRepos({ cursor: nextCursor, q: applied.q, owner: applied.owner, append: true })
  }

  if (accountLoading && !account) {
    return <InlineLoading label="正在读取 GitHub 账号…" />
  }
  if (accountError || !account) {
    const hint = githubErrorHint(accountCode)
    return (
      <div className="rounded-[6px] border border-border bg-bg p-3">
        <ErrorState compact title="无法读取 GitHub 账号" message={accountError || '尚未连接 GitHub'} onRetry={() => void loadAccount()} />
        {hint && <p className="mt-1.5 text-[11.5px] leading-relaxed text-text-muted">{hint}</p>}
        <p className="mt-1 text-[11px] leading-relaxed text-text-faint">
          在{' '}
          <Link to="/capabilities?tab=plugins" className="text-accent underline-offset-2 hover:underline">
            能力中心 → 插件 / 连接器
          </Link>{' '}
          完成 GitHub 授权后返回刷新。
        </p>
      </div>
    )
  }

  const scopes = account.scopes.length ? account.scopes.join(', ') : '不可用（细粒度令牌或 GitHub App）'
  const selectedStillListed = selected ? items.some((item) => item.repositoryId === selected.repositoryId) : false

  return (
    <div className="space-y-2.5 rounded-[6px] border border-border bg-bg p-3" aria-label="GitHub 仓库选择器">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] leading-relaxed text-text-muted">
        <span className="font-medium text-text">账号：{account.login}</span>
        {account.name && <span className="text-text-faint">（{account.name}）</span>}
        <span className="mono text-[10.5px] text-text-faint">scope: {scopes}</span>
        <span className="text-[10.5px] text-text-faint">
          组织 {account.organizations.length} 个 · 更新于 {new Date(account.observedAt).toLocaleString('zh-CN', { hour12: false })}
        </span>
      </div>
      {account.organizationsPartial && (
        <div role="alert" className="flex items-start gap-1.5 rounded-[5px] border border-border bg-warn-soft px-2 py-1.5 text-[11px] leading-relaxed text-warn">
          <ShieldAlert size={12} className="mt-0.5 shrink-0" />
          组织列表部分失败{account.organizationsError ? `（${account.organizationsError.message}）` : ''}；下拉框仅包含已加载组织，不代表全部身份。
        </div>
      )}

      <div className="grid gap-2 sm:grid-cols-[minmax(0,150px)_minmax(0,1fr)_auto]">
        <div>
          <label className="label" htmlFor="gh-owner">
            身份 / 组织
          </label>
          <select
            id="gh-owner"
            className="select"
            value={owner}
            disabled={disabled || listLoading}
            onChange={(event) => {
              const value = event.target.value
              setOwner(value)
              applyQuery(value, q)
            }}
          >
            <option value="">全部可访问仓库</option>
            <option value={account.login}>仅个人（{account.login}）</option>
            {account.organizations.map((org) => (
              <option key={org.login} value={org.login}>
                {org.login}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="gh-search">
            搜索仓库
          </label>
          <input
            id="gh-search"
            className="input"
            value={q}
            disabled={disabled || listLoading}
            onChange={(event) => setQ(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                event.preventDefault()
                applyQuery(owner, q)
              }
            }}
            placeholder="仓库名或描述关键词（默认匹配已加载页）"
            autoComplete="off"
          />
        </div>
        <div className="flex items-end gap-1.5">
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || listLoading}
            onClick={() => applyQuery(owner, q)}
          >
            <Search size={12} />
            搜索
          </button>
          <button
            type="button"
            className="btn btn-sm btn-icon"
            disabled={disabled || listLoading}
            onClick={() => applyQuery(owner, applied.q)}
            aria-label="刷新仓库列表"
            title="刷新仓库列表"
          >
            <RefreshCw size={12} />
          </button>
        </div>
      </div>

      <div className="text-[10.5px] leading-relaxed text-text-faint">
        {searchScope === 'loaded'
          ? '搜索仅匹配当前已加载的仓库页（searchScope=loaded）；继续加载下一页可覆盖更多仓库。'
          : '未输入关键词时显示当前页全部可访问仓库；分页游标绑定当前账号与查询。'}
        {observedAt && ` 最近更新：${new Date(observedAt).toLocaleString('zh-CN', { hour12: false })}。`}
      </div>

      {selected && (
        <div className="rounded-[5px] border border-accent/40 bg-accent-soft px-2.5 py-1.5 text-[11.5px] text-text">
          已选择仓库：<span className="mono">{selected.fullName}</span>（{visibilityLabel(selected.visibility)} · 默认分支{' '}
          <span className="mono">{selected.defaultBranch || '未知'}</span>）
          {!selectedStillListed && items.length > 0 && <span className="ml-1 text-[10.5px] text-text-faint">不在当前列表中</span>}
        </div>
      )}

      {partial && (
        <div role="alert" className="flex flex-wrap items-center gap-2 rounded-[5px] border border-border bg-warn-soft px-2.5 py-1.5 text-[11px] leading-relaxed text-warn">
          <span className="min-w-0 flex-1">{partial}（当前结果不是全量，可重试）</span>
          {nextCursor && (
            <button type="button" className="btn btn-xs" onClick={loadMore} disabled={disabled || listLoading}>
              重试
            </button>
          )}
        </div>
      )}

      {listError ? (
        <div>
          <ErrorState
            compact
            title="读取 GitHub 仓库失败"
            message={listError}
            onRetry={() => applyQuery(applied.owner, applied.q)}
          />
          {githubErrorHint(listErrorCode) && (
            <p className="mt-1 text-[11px] leading-relaxed text-text-muted">{githubErrorHint(listErrorCode)}</p>
          )}
        </div>
      ) : (
        <>
          {listLoading && items.length === 0 ? (
            <InlineLoading label="正在读取仓库列表…" />
          ) : items.length === 0 ? (
            <div className="rounded-[5px] border border-dashed border-border px-3 py-4 text-center text-[11.5px] leading-relaxed text-text-muted">
              {listLoading ? '加载中…' : '当前页没有匹配的仓库。可切换组织、修改关键词，或加载下一页。'}
            </div>
          ) : (
            <ul className="max-h-56 space-y-1 overflow-y-auto pr-1" role="listbox" aria-label="GitHub 仓库">
              {items.map((repo) => {
                const active = selected?.repositoryId === repo.repositoryId
                const unavailable = !repo.canRead
                return (
                  <li key={repo.repositoryId}>
                    <button
                      type="button"
                      role="option"
                      aria-selected={active}
                      disabled={disabled || unavailable}
                      onClick={() =>
                        onSelect({
                          repositoryId: repo.repositoryId,
                          fullName: repo.fullName,
                          defaultBranch: repo.defaultBranch,
                          visibility: repo.visibility,
                        })
                      }
                      className={clsx(
                        'flex w-full flex-wrap items-center gap-1.5 rounded-[5px] border px-2 py-1.5 text-left transition-colors',
                        active ? 'border-accent bg-accent-soft' : 'border-border bg-bg-elev hover:border-border-strong',
                        unavailable && 'cursor-not-allowed opacity-60',
                      )}
                      title={repo.fullName}
                    >
                      <span className="mono min-w-0 flex-1 break-all text-[11.5px] text-text">{repo.fullName}</span>
                      <span className="rounded-[3px] bg-bg-elev2 px-1 text-[10px] text-text-muted">{visibilityLabel(repo.visibility)}</span>
                      {repo.archived && <span className="rounded-[3px] bg-warn-soft px-1 text-[10px] text-warn">已归档</span>}
                      {unavailable && <span className="rounded-[3px] bg-danger-soft px-1 text-[10px] text-danger">无读取权限</span>}
                      <span className="mono text-[10px] text-text-faint">默认 {repo.defaultBranch || '—'}</span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[10.5px] text-text-faint">
              已加载 {items.length} 个仓库{nextCursor ? '，还有更多分页' : '，已到末尾'}
            </span>
            {nextCursor && (
              <button type="button" className="btn btn-xs" onClick={loadMore} disabled={disabled || listLoading}>
                {listLoading ? '加载中…' : '加载更多仓库'}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  )
}
