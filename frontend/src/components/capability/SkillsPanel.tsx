import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Ban,
  BookOpen,
  Download,
  FileText,
  History,
  PackagePlus,
  Puzzle,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Settings2,
  Trash2,
  Upload,
} from 'lucide-react'
import clsx from 'clsx'
import Editor from '@monaco-editor/react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { useSkillAttachments, useSkillDiff, useSkillFile, useSkillVersions, useSkills } from '../../lib/queries'
import { capabilityAvailable } from '../../lib/capabilityUtils'
import { ConfirmDialog, Modal } from '../ui/Modal'
import { EmptyState, ErrorState, InlineLoading, LoadingBlock } from '../ui/primitives'
import { CountChip, StateBadge } from './common'
import { DiffViewer } from './DiffViewer'
import { SkillScope } from './SkillScope'
import type { Skill, SkillVersion } from '../../lib/types'

const SKILL_STATUS: Record<string, { label: string; tone: 'success' | 'info' | 'neutral' }> = {
  installed: { label: '已登记（本地）', tone: 'success' },
  quarantined: { label: '本地已导入 · 待核验', tone: 'neutral' },
  external: { label: '平台运行时提供', tone: 'info' },
}

const ATTACHMENT_KIND: Record<string, { label: string; tone: 'success' | 'info' | 'warn' | 'neutral' }> = {
  skill_md: { label: 'SKILL.md', tone: 'success' },
  script: { label: '脚本', tone: 'warn' },
  doc: { label: '文档', tone: 'info' },
  config: { label: '配置', tone: 'neutral' },
  asset: { label: '资源', tone: 'neutral' },
}

function previewLanguage(path: string): string {
  const lower = path.toLowerCase()
  if (lower.endsWith('.md') || lower.endsWith('.markdown')) return 'markdown'
  if (lower.endsWith('.py')) return 'python'
  if (lower.endsWith('.ts') || lower.endsWith('.tsx')) return 'typescript'
  if (lower.endsWith('.js') || lower.endsWith('.mjs')) return 'javascript'
  if (lower.endsWith('.json')) return 'json'
  if (lower.endsWith('.yaml') || lower.endsWith('.yml')) return 'yaml'
  if (lower.endsWith('.sh')) return 'shell'
  return 'plaintext'
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 4000)
}

type InstallMode = 'git' | 'dir'

export function SkillsPanel({ embedded = false }: { embedded?: boolean } = {}) {
  const { resolvedTheme, toast } = useAppState()
  const queryClient = useQueryClient()
  const [category, setCategory] = useState('all')
  const [query, setQuery] = useState('')
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [scopeOpen, setScopeOpen] = useState(false)
  const [previewPath, setPreviewPath] = useState('SKILL.md')
  const [editDraft, setEditDraft] = useState<string | null>(null)
  const [editError, setEditError] = useState('')
  const [versionsOpen, setVersionsOpen] = useState(true)
  const [compare, setCompare] = useState<{ from: number; to: number } | null>(null)
  const [rollbackTarget, setRollbackTarget] = useState<SkillVersion | null>(null)
  const [uninstallOpen, setUninstallOpen] = useState(false)
  const [installOpen, setInstallOpen] = useState(false)
  const [installMode, setInstallMode] = useState<InstallMode>('dir')
  const [installForm, setInstallForm] = useState({ url: '', ref: '', source_dir: '', key: '', name: '' })
  const [installError, setInstallError] = useState('')
  const importInputRef = useRef<HTMLInputElement | null>(null)
  const updateInputRef = useRef<HTMLInputElement | null>(null)

  const skillsQuery = useSkills({
    category: category === 'all' ? undefined : category,
    query: query.trim() || undefined,
  })
  const data = skillsQuery.data
  const skills = data?.skills ?? []
  const categories = data?.categories ?? []
  const capabilities = data?.capabilities ?? {}
  const selected: Skill | null = skills.find((s) => s.key === selectedKey) ?? null
  const managed = !!selected?.managed
  const writable = !!selected?.writable

  useEffect(() => {
    // Wait until the list refetch settles: a freshly installed/imported skill is selected
    // right after invalidation, and the stale list must not reset that selection.
    if (skillsQuery.isLoading || skillsQuery.isFetching) return
    if (skills.length === 0) {
      setSelectedKey(null)
      return
    }
    if (!selectedKey || !skills.some((s) => s.key === selectedKey)) setSelectedKey(skills[0].key)
  }, [skills, skillsQuery.isLoading, skillsQuery.isFetching, selectedKey])

  // Switching skill resets every per-skill panel.
  useEffect(() => {
    setPreviewPath('SKILL.md')
    setScopeOpen(false)
    setEditDraft(null)
    setEditError('')
    setCompare(null)
    setVersionsOpen(true)
  }, [selectedKey])

  const fileQuery = useSkillFile(selected?.key ?? null, previewPath)
  const attachmentsQuery = useSkillAttachments(selected?.key ?? null)
  const versionsQuery = useSkillVersions(selected?.key ?? null)
  const diffQuery = useSkillDiff(selected?.key ?? null, compare?.from ?? null, compare?.to ?? null)

  const enabledCount = skills.filter((s) => s.enabled).length

  const capabilityRows = useMemo(
    () =>
      ['read', 'read_file', 'attachments', 'enable_scope', 'edit_skill_md', 'install', 'import', 'export', 'update', 'rollback', 'uninstall'].map((key) => ({
        key,
        cap: capabilities[key],
      })),
    [capabilities],
  )

  const invalidateSkill = (key: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['skills'] }),
      queryClient.invalidateQueries({ queryKey: ['skill', key] }),
      queryClient.invalidateQueries({ queryKey: ['skill-file', key] }),
      queryClient.invalidateQueries({ queryKey: ['skill-attachments', key] }),
      queryClient.invalidateQueries({ queryKey: ['skill-versions', key] }),
      queryClient.invalidateQueries({ queryKey: ['skill-scope', key] }),
      queryClient.invalidateQueries({ queryKey: ['skill-diff', key] }),
    ])

  const saveFileMutation = useMutation({
    mutationFn: () =>
      api.writeSkillFile(selected?.key as string, {
        path: previewPath,
        content: editDraft ?? '',
        expected_sha256: fileQuery.data?.sha256 ?? null,
      }),
    onSuccess: (res) => {
      setEditDraft(null)
      setEditError('')
      toast('success', '文件已保存', `${res.path} · v${res.version}`)
      invalidateSkill(selected?.key as string)
    },
    onError: async (err) => {
      const msg = errorMessage(err)
      setEditError(msg)
      toast('error', '保存文件失败', msg)
      await fileQuery.refetch()
    },
  })

  const installMutation = useMutation({
    mutationFn: () => {
      if (installMode === 'git') {
        if (!installForm.url.trim()) throw new Error('请填写 Git 仓库地址')
        return api.installSkill({
          url: installForm.url.trim(),
          ref: installForm.ref.trim() || undefined,
          key: installForm.key.trim() || undefined,
          name: installForm.name.trim() || undefined,
        })
      }
      if (!installForm.source_dir.trim()) throw new Error('请填写本机技能目录（需包含 SKILL.md）')
      return api.installSkill({
        source_dir: installForm.source_dir.trim(),
        key: installForm.key.trim() || undefined,
        name: installForm.name.trim() || undefined,
      })
    },
    onSuccess: async (created) => {
      setInstallOpen(false)
      setInstallError('')
      setInstallForm({ url: '', ref: '', source_dir: '', key: '', name: '' })
      setCategory('all')
      setQuery('')
      toast('success', created.status === 'quarantined' ? '技能已导入，暂不注入模型' : '技能已安装为托管技能', `${created.name} · v${created.version}`)
      await invalidateSkill(created.key)
      setSelectedKey(created.key)
    },
    onError: (err) => {
      const msg = errorMessage(err)
      setInstallError(msg)
    },
  })

  const importMutation = useMutation({
    mutationFn: async (file: File) => {
      const data = await file.arrayBuffer()
      return api.importSkillZip(data, { note: `导入 ${file.name}` })
    },
    onSuccess: async (created) => {
      setCategory('all')
      setQuery('')
      toast('success', 'zip 技能包已导入', `${created.name} · v${created.version}`)
      await invalidateSkill(created.key)
      setSelectedKey(created.key)
    },
    onError: (err) => toast('error', '导入技能失败', errorMessage(err)),
  })

  const updateMutation = useMutation({
    mutationFn: async (file: File) => {
      const data = await file.arrayBuffer()
      return api.updateSkillZip(selected?.key as string, data, `上传 ${file.name} 更新`)
    },
    onSuccess: (updated) => {
      setEditDraft(null)
      setCompare(null)
      toast('success', '技能已更新', `${updated.name} · v${updated.version}（旧版本已保留快照）`)
      invalidateSkill(updated.key)
      void fileQuery.refetch()
    },
    onError: (err) => toast('error', '更新技能失败', errorMessage(err)),
  })

  const exportMutation = useMutation({
    mutationFn: () => api.exportSkillZip(selected?.key as string),
    onSuccess: ({ blob, filename }) => {
      saveBlob(blob, filename || `${selected?.key ?? 'skill'}.zip`)
      toast('success', '技能已导出', filename || `${selected?.key}.zip`)
    },
    onError: (err) => toast('error', '导出技能失败', errorMessage(err)),
  })

  const rollbackMutation = useMutation({
    mutationFn: (toVersion: number) => api.rollbackSkill(selected?.key as string, toVersion),
    onSuccess: (updated) => {
      setRollbackTarget(null)
      setCompare(null)
      setEditDraft(null)
      toast('success', '已回滚版本', `${updated.name} · 记录为 v${updated.version}`)
      invalidateSkill(updated.key)
      void fileQuery.refetch()
    },
    onError: (err) => {
      setRollbackTarget(null)
      toast('error', '回滚失败', errorMessage(err))
    },
  })

  const uninstallMutation = useMutation({
    mutationFn: () => api.uninstallSkill(selected?.key as string),
    onSuccess: () => {
      const key = selected?.key as string
      setUninstallOpen(false)
      toast('success', '已卸载托管技能', key)
      setSelectedKey(null)
      void queryClient.invalidateQueries({ queryKey: ['skills'] })
      void queryClient.invalidateQueries({ queryKey: ['experts'] })
      void queryClient.invalidateQueries({ queryKey: ['skill-versions', key] })
    },
    onError: (err) => {
      setUninstallOpen(false)
      toast('error', '卸载失败', errorMessage(err))
    },
  })

  const triggerImport = () => {
    if (importInputRef.current) {
      importInputRef.current.value = ''
      importInputRef.current.click()
    }
  }
  const triggerUpdate = () => {
    if (updateInputRef.current) {
      updateInputRef.current.value = ''
      updateInputRef.current.click()
    }
  }

  const versions = versionsQuery.data?.versions ?? []
  const currentVersion = versionsQuery.data?.current_version ?? null
  const fileDirty = editDraft !== null && editDraft !== (fileQuery.data?.content ?? '')

  return (
    <div className={embedded ? 'min-h-0 lg:grid lg:grid-cols-[300px_minmax(0,1fr)]' : 'flex h-full min-h-0'}>
      <input
        ref={importInputRef}
        type="file"
        accept=".zip,application/zip"
        className="hidden"
        aria-label="导入 zip 技能包文件"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) importMutation.mutate(f)
        }}
      />
      <input
        ref={updateInputRef}
        type="file"
        accept=".zip,application/zip"
        className="hidden"
        aria-label="上传技能新版本 zip 文件"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) updateMutation.mutate(f)
        }}
      />

      {/* left list */}
      <div className={embedded ? 'border-b border-border lg:flex lg:flex-col lg:border-b-0 lg:border-r' : 'flex w-[300px] shrink-0 flex-col border-r border-border'}>
        <div className="shrink-0 space-y-2 border-b border-border p-3">
          <div className="relative">
            <Search size={12} className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-faint" />
            <input
              className="input h-7 pl-7 text-[12px]"
              placeholder="搜索技能名称、场景…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="搜索技能"
            />
          </div>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              className={clsx(
                'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
                category === 'all' ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
              )}
              onClick={() => setCategory('all')}
            >
              全部 <CountChip count={data?.total ?? 0} active={category === 'all'} />
            </button>
            {categories.map((c) => (
              <button
                key={c.key}
                type="button"
                title={c.description}
                className={clsx(
                  'inline-flex h-6 items-center gap-1 rounded-[4px] border px-1.5 text-[11px] transition-colors',
                  category === c.key ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
                )}
                onClick={() => setCategory(c.key)}
              >
                {c.label}
              </button>
            ))}
          </div>
        </div>

        <div className={embedded ? 'p-2' : 'scroll-area min-h-0 flex-1 overflow-y-auto p-2'}>
          {skillsQuery.isLoading ? (
            <LoadingBlock label="正在读取技能清单…" rows={4} />
          ) : skillsQuery.isError ? (
            <ErrorState compact title="读取技能清单失败" message={errorMessage(skillsQuery.error)} onRetry={() => void skillsQuery.refetch()} />
          ) : skills.length === 0 ? (
            <EmptyState
              icon={<Puzzle size={18} />}
              title={query || category !== 'all' ? '没有匹配的技能' : '技能清单为空'}
              description="后端只登记真实存在的技能包；可以安装托管技能或导入 zip。"
              className="!py-8"
            />
          ) : (
            <ul className="space-y-1" aria-label="技能列表">
              {skills.map((skill) => {
                const active = skill.key === selected?.key
                const meta = SKILL_STATUS[skill.status] ?? { label: skill.status, tone: 'neutral' as const }
                return (
                  <li key={skill.key}>
                    <button
                      type="button"
                      onClick={() => setSelectedKey(skill.key)}
                      aria-current={active ? 'true' : undefined}
                      className={clsx(
                        'flex w-full flex-col gap-0.5 rounded-[6px] border px-2.5 py-2 text-left transition-colors',
                        active
                          ? 'border-[color-mix(in_srgb,var(--accent)_50%,transparent)] bg-accent-soft'
                          : 'border-transparent hover:border-border hover:bg-bg-hover',
                      )}
                    >
                      <span className="flex items-center gap-1.5">
                        <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-text">{skill.name}</span>
                        {skill.managed && <StateBadge tone="accent">托管</StateBadge>}
                        <StateBadge tone={meta.tone}>{meta.label}</StateBadge>
                      </span>
                      <span className="line-clamp-2 text-[11.5px] leading-relaxed text-text-muted">{skill.summary}</span>
                      <span className="mono text-[10.5px] text-text-faint">{skill.source_ref}</span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        <div className="shrink-0 border-t border-border px-3 py-2 text-[11px] text-text-faint">
          已登记 {data?.total ?? 0} 项 · 已启用 {enabledCount} 项 · 托管 {skills.filter((s) => s.managed).length} 项
        </div>
      </div>

      {/* right detail */}
      <div className={embedded ? 'min-w-0' : 'scroll-area min-w-0 flex-1 overflow-y-auto'}>
        {!selected ? (
          <EmptyState
            icon={<Puzzle size={18} />}
            title="选择一个技能查看详情"
            description="技能说明、SKILL.md 原文、版本差异与启用范围来自后端 /api/skills。"
            className="!py-16"
          />
        ) : (
          <div className="mx-auto max-w-[920px] space-y-4 p-4">
            <header className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] border border-border bg-bg-elev2">
                <Puzzle size={18} className="text-accent-strong" />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-text">{selected.name}</h2>
                  <span className="mono text-[11px] text-text-faint">{selected.key}</span>
                  <StateBadge tone={(SKILL_STATUS[selected.status] ?? { tone: 'neutral' as const }).tone}>
                    {(SKILL_STATUS[selected.status] ?? { label: selected.status }).label}
                  </StateBadge>
                  {managed ? <StateBadge tone="accent">托管 · v{selected.current_version ?? selected.version}</StateBadge> : <StateBadge tone="neutral">内置只读</StateBadge>}
                  {!selected.enabled && <StateBadge tone="neutral" icon={Ban}>未启用</StateBadge>}
                </div>
                <p className="mt-1 text-[12.5px] leading-relaxed text-text-muted">{selected.summary}</p>
              </div>
            </header>

            {/* operation bar */}
            <div className="flex flex-wrap items-center gap-1.5 rounded-[8px] border border-border bg-bg-elev px-3 py-2.5">
              <button type="button" className="btn btn-sm" onClick={() => setScopeOpen((v) => !v)} aria-expanded={scopeOpen}>
                <Settings2 size={12} />
                启用范围
              </button>
              <button type="button" className="btn btn-sm btn-primary" onClick={() => { setInstallError(''); setInstallOpen(true) }}>
                <PackagePlus size={12} />
                安装
              </button>
              <button type="button" className="btn btn-sm" onClick={triggerImport} disabled={importMutation.isPending} title="上传 zip 技能包（含 SKILL.md）导入为托管技能">
                <Upload size={12} />
                {importMutation.isPending ? '导入中…' : '导入'}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => exportMutation.mutate()} disabled={exportMutation.isPending} title="把技能目录与元数据导出为 zip">
                <Download size={12} />
                {exportMutation.isPending ? '导出中…' : '导出'}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={triggerUpdate}
                disabled={!managed || updateMutation.isPending}
                title={managed ? '上传新版本 zip 更新托管技能（旧版本保留快照）' : '只有托管技能可以更新；内置技能为只读'}
              >
                <RefreshCw size={12} className={updateMutation.isPending ? 'animate-spin' : ''} />
                更新
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setUninstallOpen(true)}
                disabled={!managed || uninstallMutation.isPending}
                title={managed ? '卸载托管技能并解除专家绑定' : '只有托管技能可以卸载'}
              >
                <Trash2 size={12} />
                卸载
              </button>
              <span className="ml-auto text-[11px] text-text-faint">
                {managed ? '托管技能：可编辑 SKILL.md、更新、回滚与卸载' : '仓库 / 用户目录技能只读；导出后可重新导入为托管技能再编辑'}
              </span>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <InfoCard title="分类与来源">
                <dl className="space-y-1.5 text-[12px]">
                  <Row k="分类" v={categories.find((c) => c.key === selected.category)?.label ?? selected.category} />
                  <Row k="来源" v={`${selected.source} · ${selected.source_ref}`} mono />
                  <Row k="版本" v={selected.version} mono />
                  <Row k="许可证" v={selected.license} mono />
                  <Row k="支持平台" v={selected.platforms.join(' / ') || '—'} />
                  <Row k="依赖" v={selected.dependencies.length ? selected.dependencies.join('、') : '无'} />
                </dl>
              </InfoCard>
              <InfoCard title="适用场景与示例">
                <div className="flex flex-wrap gap-1.5">
                  {selected.scenarios.map((s) => (
                    <span key={s} className="badge badge-accent">
                      {s}
                    </span>
                  ))}
                </div>
                <div className="mt-2 rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2 text-[12px] leading-relaxed text-text-muted">
                  <span className="text-text-faint">示例：</span>
                  {selected.example}
                </div>
                {selected.note && <p className="mt-2 text-[11.5px] leading-relaxed text-text-faint">{selected.note}</p>}
              </InfoCard>
            </div>

            {scopeOpen && <SkillScope skillKey={selected.key} />}

            {/* SKILL.md editor + attachments */}
            <section className="overflow-hidden rounded-[8px] border border-border">
              <div className="flex flex-wrap items-center gap-2 border-b border-border bg-bg-elev px-3 py-2">
                <FileText size={13} className="text-text-faint" />
                <span className="text-[12px] font-medium text-text">
                  {previewPath === 'SKILL.md' ? 'SKILL.md 预览' : `${previewPath}`}（{writable ? '可编辑' : '只读'}）
                </span>
                {fileQuery.data && (
                  <span className="mono text-[11px] text-text-faint">
                    {formatBytes(fileQuery.data.size)} · sha256 {fileQuery.data.sha256.slice(0, 12)}…
                  </span>
                )}
                {fileQuery.isFetching && <InlineLoading label="读取中…" />}
                {fileDirty && <span className="badge badge-warn">未保存</span>}
                <div className="ml-auto flex items-center gap-1.5">
                  {fileDirty && writable && (
                    <>
                      <button
                        type="button"
                        className="btn btn-xs"
                        disabled={saveFileMutation.isPending}
                        onClick={() => {
                          setEditDraft(null)
                          setEditError('')
                        }}
                      >
                        放弃修改
                      </button>
                      <button
                        type="button"
                        className="btn btn-xs btn-primary"
                        disabled={saveFileMutation.isPending}
                        onClick={() => saveFileMutation.mutate()}
                      >
                        <Save size={11} />
                        {saveFileMutation.isPending ? '保存中…' : '保存文件'}
                      </button>
                    </>
                  )}
                </div>
              </div>
              {fileQuery.isLoading ? (
                <div className="flex h-[240px] items-center justify-center text-[12px] text-text-muted">正在读取技能文件…</div>
              ) : fileQuery.isError ? (
                <div className="flex h-[240px] flex-col items-center justify-center gap-1.5 px-4 text-center">
                  <AlertTriangle size={16} className="text-warn" />
                  <div className="text-[12px] font-medium text-text">无法读取 {previewPath} 原文</div>
                  <div className="max-w-[560px] text-[11.5px] leading-relaxed text-text-muted">{errorMessage(fileQuery.error)}</div>
                  <div className="max-w-[560px] text-[11px] leading-relaxed text-text-faint">
                    后端只读取本机真实存在的技能目录（仓库、用户目录或托管技能）；未安装时不展示占位原文，也不伪造内容。
                  </div>
                </div>
              ) : (
                <div className="h-[240px]">
                  <Editor
                    height="100%"
                    path={`skill-file://${selected.key}/${previewPath}`}
                    language={previewLanguage(previewPath)}
                    theme={resolvedTheme === 'dark' ? 'vs-dark' : 'vs'}
                    value={editDraft ?? fileQuery.data?.content ?? ''}
                    onChange={(v) => {
                      if (!writable) return
                      setEditDraft(v ?? '')
                      setEditError('')
                    }}
                    options={{
                      readOnly: !writable,
                      minimap: { enabled: false },
                      fontSize: 12,
                      lineNumbers: 'on',
                      fontFamily: 'Geist Mono Variable, Cascadia Code, Consolas, monospace',
                      wordWrap: 'on',
                      scrollBeyondLastLine: false,
                      automaticLayout: true,
                    }}
                    loading={<div className="flex h-full items-center justify-center text-[12px] text-text-muted">正在加载编辑器…</div>}
                  />
                </div>
              )}
              {editError && (
                <div role="alert" className="mx-3 mt-2 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
                  保存失败：{editError}
                </div>
              )}
              <div className="border-t border-border bg-bg-elev">
                <div className="flex flex-wrap items-center gap-2 px-3 py-2 text-[11.5px] text-text-faint">
                  <BookOpen size={12} />
                  <span>附件与脚本清单（元数据；可点击切换预览，不执行脚本）</span>
                  {attachmentsQuery.data && <span className="mono">共 {attachmentsQuery.data.total} 个文件</span>}
                  {attachmentsQuery.isFetching && <InlineLoading label="读取附件…" />}
                </div>
                {attachmentsQuery.isError ? (
                  <div className="px-3 pb-2.5 text-[11.5px] leading-relaxed text-text-muted">{errorMessage(attachmentsQuery.error)}</div>
                ) : attachmentsQuery.data && attachmentsQuery.data.files.length > 0 ? (
                  <ul className="flex flex-wrap gap-1.5 px-3 pb-2.5" aria-label="技能附件列表">
                    {attachmentsQuery.data.files.map((f) => {
                      const meta = ATTACHMENT_KIND[f.kind] ?? { label: f.kind, tone: 'neutral' as const }
                      const active = f.path === previewPath
                      return (
                        <li key={f.path}>
                          <button
                            type="button"
                            onClick={() => {
                              setPreviewPath(f.path)
                              setEditDraft(null)
                              setEditError('')
                            }}
                            aria-pressed={active}
                            className={clsx(
                              'inline-flex max-w-full items-center gap-1.5 rounded-[5px] border px-2 py-1 text-left transition-colors',
                              active ? 'border-accent bg-accent-soft text-text' : 'border-border text-text-muted hover:border-border-strong hover:text-text',
                            )}
                            title={`${f.path} · ${formatBytes(f.size)} · sha256 ${f.sha256 || '—'}`}
                          >
                            <span className="mono max-w-[260px] truncate text-[11px]">{f.path}</span>
                            <StateBadge tone={meta.tone}>{meta.label}</StateBadge>
                            <span className="text-[10.5px] text-text-faint">{formatBytes(f.size)}</span>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                ) : (
                  <div className="px-3 pb-2.5 text-[11.5px] text-text-muted">技能目录中没有可列出的附件。</div>
                )}
                <div className="border-t border-border px-3 py-2 text-[11px] leading-relaxed text-text-faint">
                  读写走 <span className="mono">GET/PUT /api/skills/{'{key}'}/file</span>（sha256 冲突检测 + 版本快照）；附件元数据来自 <span className="mono">/attachments</span>。
                  {writable ? ' 保存后会生成新版本并可回滚。' : ' 内置只读技能如需编辑，请先导出并重新导入为托管技能。'}
                </div>
              </div>
            </section>

            {/* versions & diff (managed skills) */}
            {managed && (
              <section className="rounded-[8px] border border-border bg-bg-elev">
                <button
                  type="button"
                  className="flex w-full items-center gap-2 border-b border-border px-3 py-2 text-left"
                  onClick={() => setVersionsOpen((v) => !v)}
                  aria-expanded={versionsOpen}
                >
                  <History size={13} className="text-text-faint" />
                  <span className="text-[12px] font-medium text-text">版本历史与差异</span>
                  <span className="mono text-[11px] text-text-faint">共 {versions.length} 个快照</span>
                  {versionsQuery.isFetching && <InlineLoading label="读取版本…" />}
                  <span className="ml-auto text-[11px] text-text-faint">{versionsOpen ? '收起' : '展开'}</span>
                </button>
                {versionsOpen && (
                  <div className="space-y-2 p-3">
                    {versionsQuery.isError ? (
                      <div className="text-[12px] text-danger">读取版本历史失败：{errorMessage(versionsQuery.error)}</div>
                    ) : versions.length === 0 ? (
                      <div className="text-[12px] text-text-muted">暂无版本快照。</div>
                    ) : (
                      <div className="overflow-hidden rounded-[6px] border border-border">
                        <table className="qf-table">
                          <thead>
                            <tr>
                              <th>版本</th>
                              <th>说明</th>
                              <th>时间</th>
                              <th className="text-right">操作</th>
                            </tr>
                          </thead>
                          <tbody>
                            {versions.map((v) => {
                              const isCurrent = currentVersion !== null && v.version === currentVersion
                              const comparing = compare?.from === v.version
                              return (
                                <tr key={v.version} data-selected={comparing}>
                                  <td className="mono text-text">
                                    v{v.version}
                                    {isCurrent && <span className="ml-1.5 badge badge-success">当前</span>}
                                  </td>
                                  <td className="max-w-[240px] truncate text-text-muted" title={v.note}>
                                    {v.note || '—'}
                                  </td>
                                  <td className="whitespace-nowrap text-[11.5px] text-text-faint">
                                    {v.created_at ? new Date(v.created_at).toLocaleString('zh-CN', { hour12: false }) : '—'}
                                  </td>
                                  <td className="text-right">
                                    <div className="flex justify-end gap-1">
                                      {!isCurrent && currentVersion !== null && (
                                        <button
                                          type="button"
                                          className={clsx('btn btn-xs', comparing && 'btn-primary')}
                                          onClick={() => setCompare(comparing ? null : { from: v.version, to: currentVersion })}
                                        >
                                          {comparing ? '取消对比' : '与当前对比'}
                                        </button>
                                      )}
                                      {!isCurrent && (
                                        <button type="button" className="btn btn-xs" onClick={() => setRollbackTarget(v)}>
                                          <RotateCcw size={10} />
                                          回滚
                                        </button>
                                      )}
                                    </div>
                                  </td>
                                </tr>
                              )
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {compare && (
                      <DiffViewer
                        diff={diffQuery.data}
                        loading={diffQuery.isLoading}
                        error={diffQuery.isError ? errorMessage(diffQuery.error) : null}
                      />
                    )}
                  </div>
                )}
              </section>
            )}

            {/* capability matrix from backend */}
            <section className="rounded-[8px] border border-border bg-bg-elev">
              <div className="border-b border-border px-3 py-2 text-[12px] font-medium text-text">能力矩阵（后端声明）</div>
              <div className="grid gap-1.5 p-3 sm:grid-cols-3">
                {capabilityRows.map(({ key, cap }) => {
                  const ok = capabilityAvailable(cap)
                  return (
                    <div
                      key={key}
                      className={clsx(
                        'rounded-[6px] border px-2.5 py-2',
                        ok ? 'border-border bg-bg-elev2' : 'border-dashed border-border-strong bg-bg',
                      )}
                      title={cap?.note ?? ''}
                    >
                      <div className="flex items-center gap-1.5">
                        <span className={clsx('h-[5px] w-[5px] rounded-full', ok ? 'bg-success' : 'bg-text-faint opacity-60')} />
                        <span className="mono text-[11.5px] text-text">{key}</span>
                        <span className={clsx('ml-auto text-[10.5px]', ok ? 'text-success' : 'text-text-faint')}>
                          {ok ? '可用' : '不可用'}
                        </span>
                      </div>
                      <div className="mt-1 text-[11px] leading-relaxed text-text-muted">{cap?.note ?? '后端未声明'}</div>
                    </div>
                  )
                })}
              </div>
            </section>
          </div>
        )}
      </div>

      {/* install modal */}
      <Modal
        open={installOpen}
        onClose={() => setInstallOpen(false)}
        title="安装托管技能"
        description="导入本机目录（需包含 SKILL.md）到托管区，可查看和编辑。Git 远程拉取和未经工件核验的真实模型注入暂不开放。"
        className="max-w-[560px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={() => setInstallOpen(false)} disabled={installMutation.isPending}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={() => installMutation.mutate()} disabled={installMutation.isPending}>
              {installMutation.isPending ? '安装中…' : '安装'}
            </button>
          </>
        }
      >
        <div className="space-y-3">
          {installError && (
            <div role="alert" className="rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-3 py-2 text-[12px] text-danger">
              {installError}
            </div>
          )}
          <div>
            <label className="label" htmlFor="skill-install-mode">
              安装来源
            </label>
            <select id="skill-install-mode" className="select mt-1" value={installMode} onChange={(e) => setInstallMode(e.target.value as InstallMode)}>
              <option value="git" disabled>Git 仓库地址（待工件核验）</option>
              <option value="dir">本机技能目录</option>
            </select>
          </div>
          {installMode === 'git' ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="label" htmlFor="skill-install-url">
                  Git 仓库地址
                </label>
                <input
                  id="skill-install-url"
                  className="input mono mt-1"
                  value={installForm.url}
                  onChange={(e) => setInstallForm({ ...installForm, url: e.target.value })}
                  placeholder="https://github.com/owner/skill-repo.git"
                />
              </div>
              <div>
                <label className="label" htmlFor="skill-install-ref">
                  分支 / 标签（可选）
                </label>
                <input
                  id="skill-install-ref"
                  className="input mono mt-1"
                  value={installForm.ref}
                  onChange={(e) => setInstallForm({ ...installForm, ref: e.target.value })}
                  placeholder="main / v1.0.0"
                />
              </div>
            </div>
          ) : (
            <div>
              <label className="label" htmlFor="skill-install-dir">
                本机技能目录（含 SKILL.md）
              </label>
              <input
                id="skill-install-dir"
                className="input mono mt-1"
                value={installForm.source_dir}
                onChange={(e) => setInstallForm({ ...installForm, source_dir: e.target.value })}
                placeholder="D:/skills/my-skill"
              />
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="label" htmlFor="skill-install-key">
                技能 key（可选）
              </label>
              <input
                id="skill-install-key"
                className="input mono mt-1"
                value={installForm.key}
                onChange={(e) => setInstallForm({ ...installForm, key: e.target.value })}
                placeholder="留空由名称生成"
              />
            </div>
            <div>
              <label className="label" htmlFor="skill-install-name">
                显示名称（可选）
              </label>
              <input
                id="skill-install-name"
                className="input mt-1"
                value={installForm.name}
                onChange={(e) => setInstallForm({ ...installForm, name: e.target.value })}
                placeholder="默认取 SKILL.md 的 name 或目录名"
              />
            </div>
          </div>
          <p className="text-[11px] leading-relaxed text-text-faint">
            安装前请核对来源；后端不会自动执行技能内的脚本，也不会跳过路径与体积校验。
          </p>
        </div>
      </Modal>

      {/* rollback confirm */}
      <ConfirmDialog
        open={!!rollbackTarget}
        title={`回滚「${selected?.name ?? ''}」到 v${rollbackTarget?.version ?? ''}？`}
        description="托管技能的文件将恢复为该版本快照的内容，并记录为一个新的版本号（历史快照不会丢失）。"
        confirmLabel="回滚"
        tone="danger"
        loading={rollbackMutation.isPending}
        onCancel={() => setRollbackTarget(null)}
        onConfirm={() => {
          if (rollbackTarget) rollbackMutation.mutate(rollbackTarget.version)
        }}
      />

      {/* uninstall confirm */}
      <ConfirmDialog
        open={uninstallOpen}
        title={`卸载托管技能「${selected?.name ?? ''}」？`}
        description="会删除托管技能目录、版本历史与启用范围，并从所有专家的 allowed_tools 中移除 skill: 绑定；操作不可撤销（可重新导入 zip）。"
        confirmLabel="卸载"
        tone="danger"
        loading={uninstallMutation.isPending}
        onCancel={() => setUninstallOpen(false)}
        onConfirm={() => uninstallMutation.mutate()}
      />
    </div>
  )
}

function InfoCard({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-[8px] border border-border bg-bg-elev">
      <div className="border-b border-border px-3 py-2 text-[12px] font-medium text-text">{title}</div>
      <div className="p-3">{children}</div>
    </section>
  )
}

function Row({ k, v, mono }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="flex items-start gap-2">
      <span className="w-[68px] shrink-0 text-text-faint">{k}</span>
      <span className={clsx('min-w-0 break-all text-text', mono && 'mono text-[11.5px]')}>{v}</span>
    </div>
  )
}
