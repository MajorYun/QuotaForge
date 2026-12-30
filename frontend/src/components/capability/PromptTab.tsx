import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Editor, { loader } from '@monaco-editor/react'
import clsx from 'clsx'
import { AlertTriangle, Check, Copy, History, Save } from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { formatDateTime } from '../../lib/format'
import { diffStats, lineDiff } from '../../lib/capabilityUtils'
import { InlineLoading } from '../ui/primitives'
import type { Expert, ExpertVersion } from '../../lib/types'

export function PromptTab({ expert, onUpdated }: { expert: Expert; onUpdated: () => void }) {
  const queryClient = useQueryClient()
  const { resolvedTheme, toast } = useAppState()
  const [draft, setDraft] = useState(expert.system_prompt || '')
  const [copied, setCopied] = useState(false)
  const [compareTo, setCompareTo] = useState<number | null>(null)
  const [saveError, setSaveError] = useState('')
  const lastIdRef = useRef(expert.id)

  useEffect(() => {
    if (lastIdRef.current !== expert.id) {
      lastIdRef.current = expert.id
      setDraft(expert.system_prompt || '')
      setCompareTo(null)
      setSaveError('')
    }
  }, [expert.id, expert.system_prompt])

  const dirty = draft !== (expert.system_prompt || '')
  const editable = !expert.builtin

  const versionsQuery = useQuery({
    queryKey: ['expert-versions', expert.id],
    queryFn: () => api.expertVersions(expert.id),
    enabled: !expert.builtin,
    staleTime: 5000,
  })
  const versions: ExpertVersion[] = versionsQuery.data?.versions ?? []

  const saveMutation = useMutation({
    mutationFn: (prompt: string) => api.updateExpert(expert.id, { system_prompt: prompt }),
    onSuccess: () => {
      setSaveError('')
      toast('success', '提示词已保存', `新版本 v${expert.version + 1} 已写入角色版本历史`)
      void queryClient.invalidateQueries({ queryKey: ['experts'] })
      void queryClient.invalidateQueries({ queryKey: ['expert-versions', expert.id] })
      void queryClient.invalidateQueries({ queryKey: ['teams'] })
      void queryClient.invalidateQueries({ queryKey: ['expert-categories'] })
      onUpdated()
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setSaveError(msg)
      toast('error', '保存提示词失败', msg)
    },
  })

  const snapshotText = (snapshot: Record<string, unknown> | undefined): string => {
    if (!snapshot) return ''
    const sp = snapshot.system_prompt
    return typeof sp === 'string' ? sp : ''
  }

  const latestVersion = versions[0]
  const compareSource = compareTo !== null ? versions.find((v) => v.version === compareTo) : null
  const compareTarget = latestVersion ? snapshotText(latestVersion.snapshot) : ''

  const diff = useMemo(() => {
    if (compareTo === null) return null
    return lineDiff(snapshotText(compareSource?.snapshot), compareTarget || draft)
  }, [compareTo, compareSource, compareTarget, draft])

  const stats = diff ? diffStats(diff) : null

  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(draft)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1400)
    } catch {
      toast('error', '复制失败', '当前环境不允许访问剪贴板')
    }
  }

  return (
    <div className="space-y-3 p-4">
      {expert.builtin && (
        <div className="flex items-start gap-2.5 rounded-[8px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3.5 py-2.5 text-[12px] leading-relaxed text-text">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" />
          <span>
            这是内置角色模板，模板本身不可直接编辑（后端返回 400）。请先在「AI 团队」中用该模板创建角色，或点击「复制为自定义专家」后再修改提示词、版本对比与回滚。
          </span>
        </div>
      )}

      <div className="overflow-hidden rounded-[8px] border border-border">
        <div className="flex h-[36px] items-center gap-2 border-b border-border bg-bg-elev px-2.5">
          <span className="mono min-w-0 flex-1 truncate text-[12px] text-text">
            {expert.name}.prompt.md
            <span className="ml-2 text-[11px] text-text-faint">v{expert.version}</span>
          </span>
          {dirty && <span className="badge badge-warn">未保存</span>}
          {!editable && <span className="badge">只读</span>}
          <button type="button" className="btn btn-icon h-[24px] w-[24px]" onClick={() => void copyPrompt()} title="复制提示词" aria-label="复制提示词">
            {copied ? <Check size={13} className="text-success" /> : <Copy size={13} />}
          </button>
          {editable && dirty && (
            <>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setDraft(expert.system_prompt || '')
                  setSaveError('')
                }}
                disabled={saveMutation.isPending}
              >
                放弃修改
              </button>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={() => saveMutation.mutate(draft)}
                disabled={saveMutation.isPending}
              >
                {saveMutation.isPending ? <InlineLoading label="保存中…" /> : <><Save size={12} />保存并生成新版本</>}
              </button>
            </>
          )}
        </div>
        <div className="h-[300px]">
          <Editor
            height="100%"
            path={`expert-prompt://${expert.id}`}
            language="markdown"
            theme={resolvedTheme === 'dark' ? 'vs-dark' : 'vs'}
            beforeMount={(m) => {
              try {
                loader.config({ paths: { vs: '/monaco/vs' } })
              } catch {
                /* already configured */
              }
              const editorNs = (m as { editor?: { defineTheme: (name: string, theme: Record<string, unknown>) => void } }).editor
              if (editorNs) {
                try {
                  editorNs.defineTheme('qf-prompt-dark', {
                    base: 'vs-dark',
                    inherit: true,
                    rules: [],
                    colors: { 'editor.background': '#0f1115', 'editorGutter.background': '#0f1115' },
                  })
                } catch {
                  /* already defined */
                }
              }
            }}
            value={draft}
            onChange={(v) => setDraft(v ?? '')}
            options={{
              readOnly: !editable,
              minimap: { enabled: false },
              fontSize: 12.5,
              lineHeight: 20,
              fontFamily: 'Geist Mono Variable, Cascadia Code, Consolas, monospace',
              wordWrap: 'on',
              scrollBeyondLastLine: false,
              automaticLayout: true,
              tabSize: 2,
              padding: { top: 10 },
            }}
            loading={<div className="flex h-full items-center justify-center text-[12px] text-text-muted">正在加载 Monaco 编辑器…</div>}
          />
        </div>
      </div>

      {saveError && (
        <div role="alert" className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
          保存失败：{saveError}
        </div>
      )}

      {editable && (
        <div className="rounded-[8px] border border-border bg-bg-elev">
          <div className="flex items-center gap-2 border-b border-border px-3 py-2">
            <History size={13} className="text-text-faint" />
            <span className="text-[12px] font-medium text-text">版本对比与回滚</span>
            {versionsQuery.isLoading && <InlineLoading label="读取版本…" />}
            <span className="ml-auto text-[11px] text-text-faint">共 {versions.length} 个快照</span>
          </div>
          {versionsQuery.isError ? (
            <div className="px-3 py-2 text-[12px] text-danger">读取版本历史失败：{errorMessage(versionsQuery.error)}</div>
          ) : versions.length === 0 ? (
            <div className="px-3 py-3 text-[12px] leading-relaxed text-text-muted">
              还没有版本快照。PATCH 更新会自增版本号；版本快照的写入取决于后端（见交付说明中的联调项）。当前可直接用编辑器与「提示词」对比当前版本。
            </div>
          ) : (
            <div className="space-y-2 p-3">
              <div className="overflow-hidden rounded-[6px] border border-border">
                <table className="qf-table">
                  <thead>
                    <tr>
                      <th>版本</th>
                      <th>创建时间</th>
                      <th>说明</th>
                      <th className="text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {versions.map((v) => (
                      <tr key={v.version} data-selected={compareTo === v.version}>
                        <td className="mono text-text">v{v.version}</td>
                        <td className="text-text-muted">{formatDateTime(v.created_at)}</td>
                        <td className="max-w-[260px] truncate text-text-muted" title={v.note}>
                          {v.note || '—'}
                        </td>
                        <td className="text-right">
                          <button
                            type="button"
                            className={clsx('btn btn-xs', compareTo === v.version && 'btn-primary')}
                            onClick={() => setCompareTo(compareTo === v.version ? null : v.version)}
                          >
                            {compareTo === v.version ? '取消对比' : '与最新对比'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {diff && stats && (
                <div className="overflow-hidden rounded-[6px] border border-border">
                  <div className="flex items-center gap-3 border-b border-border bg-bg-elev px-3 py-1.5 text-[11.5px] text-text-muted">
                    <span className="font-medium text-text">
                      对比：v{compareTo} → {latestVersion ? `v${latestVersion.version}` : '当前编辑草稿'}
                    </span>
                    <span className="text-success">+{stats.added}</span>
                    <span className="text-danger">-{stats.removed}</span>
                    <span className="ml-auto text-text-faint">
                      {versions.length > 1 && compareTo !== null && latestVersion && compareTo !== latestVersion.version
                        ? `目标版本：v${latestVersion.version}`
                        : '按行比较'}
                    </span>
                  </div>
                  <div className="mono max-h-[220px] overflow-auto text-[11.5px] leading-relaxed">
                    {diff.map((line, idx) => (
                      <div
                        key={idx}
                        className={clsx(
                          'whitespace-pre-wrap break-words px-3',
                          line.type === 'add'
                            ? 'bg-success-soft text-success'
                            : line.type === 'del'
                              ? 'bg-danger-soft text-danger'
                              : 'text-text-muted',
                        )}
                      >
                        <span className="mr-2 inline-block w-3 select-none opacity-70">
                          {line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' '}
                        </span>
                        {line.text || ' '}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
