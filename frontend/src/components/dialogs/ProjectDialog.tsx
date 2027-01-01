import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { FolderOpen, FolderPlus, GitBranch } from 'lucide-react'
import clsx from 'clsx'
import { Modal } from '../ui/Modal'
import { ErrorState } from '../ui/primitives'
import { api, errorMessage } from '../../lib/api'
import { isDesktop, pickDirectory } from '../../lib/desktop'
import { useAppState } from '../../lib/store'
import { useTeams } from '../../lib/queries'
import { basename } from '../../lib/format'
import { makeImportIdempotencyKey } from '../../lib/githubImport'
import { GitHubImportFields, type GitHubRepoSelection } from './GitHubImportFields'

type ProjectSource = 'import' | 'new' | 'github'

export function ProjectDialog({
  open,
  onClose,
  initialSource = 'import',
}: {
  open: boolean
  onClose: () => void
  initialSource?: ProjectSource
}) {
  const { toast, setSelectedProjectId, setSelectedTaskId, setSidebarCollapsed } = useAppState()
  const { data: teams = [] } = useTeams()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const [source, setSource] = useState<ProjectSource>(initialSource)
  const [githubRepo, setGithubRepo] = useState<GitHubRepoSelection | null>(null)
  const [sessionNonce, setSessionNonce] = useState('')
  const [name, setName] = useState('')
  const [path, setPath] = useState('')
  const [description, setDescription] = useState('')
  const [teamId, setTeamId] = useState<number | ''>('')
  const [baseBranch, setBaseBranch] = useState('')
  const [codeDir, setCodeDir] = useState('src')
  const [artDir, setArtDir] = useState('assets')
  const [testCommand, setTestCommand] = useState('')
  const [advanced, setAdvanced] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pathHint, setPathHint] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setSource(initialSource)
    setGithubRepo(null)
    setSessionNonce(`${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`)
    setName('')
    setPath('')
    setDescription('')
    setTeamId(teams[0]?.id ?? '')
    setBaseBranch('')
    setCodeDir('src')
    setArtDir('assets')
    setTestCommand('')
    setAdvanced(false)
    setSaving(false)
    setError(null)
    setPathHint(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const selectSource = (next: ProjectSource) => {
    if (saving) return
    setSource(next)
    setError(null)
    if (next !== 'github') setGithubRepo(null)
  }

  const chooseFolder = async () => {
    const selected = await pickDirectory()
    if (!selected) {
      if (!isDesktop) setPathHint('当前是 Web 预览，浏览器无法读取本地绝对路径。桌面端会打开 Windows 原生文件夹选择器；这里也可以手动填写绝对路径。')
      return
    }
    setPathHint(null)
    setPath(selected)
    if (!name.trim()) setName(basename(selected))
  }

  const submit = async () => {
    setError(null)
    if (!name.trim()) return setError('请填写项目名称')
    if (!path.trim()) {
      return setError(source === 'github' ? '请填写导入目标文件夹（工作区内的相对名称或不存在的绝对路径）' : '请选择或填写本地文件夹的绝对路径')
    }
    if (source !== 'github' && !/^[a-zA-Z]:[\\/]|^\//.test(path.trim())) {
      return setError('项目路径需要是绝对路径，例如 D:////Projects////my-app')
    }
    if (source === 'github' && !githubRepo) return setError('请先选择要导入的 GitHub 仓库')
    if (codeDir.trim() === artDir.trim()) return setError('代码目录与美术资源目录不能相同')
    setSaving(true)
    try {
      if (source === 'github' && githubRepo) {
        const ref = baseBranch.trim() || githubRepo.defaultBranch || null
        const idempotencyKey = makeImportIdempotencyKey([
          sessionNonce,
          githubRepo.repositoryId,
          ref || '',
          path.trim(),
          teamId || '',
        ])
        const imported = await api.importGitHubProject({
          repositoryId: githubRepo.repositoryId,
          ref,
          path: path.trim(),
          idempotencyKey,
          name: name.trim(),
          description: description.trim(),
          teamId: teamId || null,
          codeDir: codeDir.trim() || 'src',
          artDir: artDir.trim() || 'assets',
        })
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['projects'] }),
          queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
          queryClient.invalidateQueries({ queryKey: ['connectors'] }),
        ])
        setSelectedTaskId(null)
        setSelectedProjectId(imported.project.id)
        setSidebarCollapsed(false)
        toast(
          'success',
          imported.idempotent ? '已复用相同导入结果' : 'GitHub 仓库已导入',
          `${imported.project.name} · 分支 ${imported.project.base_branch} · HEAD ${imported.import.headSha.slice(0, 10)}`,
        )
        onClose()
        navigate('/projects')
        return
      }
      const created = await api.createProject({
        name: name.trim(),
        path: path.trim(),
        description: description.trim(),
        source,
        base_branch: baseBranch.trim() || null,
        team_id: teamId || null,
        code_dir: codeDir.trim() || 'src',
        art_dir: artDir.trim() || 'assets',
        test_command: testCommand.trim() || null,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ])
      setSelectedTaskId(null)
      setSelectedProjectId(created.id)
      setSidebarCollapsed(false)
      toast('success', source === 'new' ? '本地项目已创建' : '本地 Git 仓库已导入', `${created.name} · 基准分支 ${created.base_branch}`)
      onClose()
      navigate('/projects')
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title="添加本地项目"
      description={
        source === 'github'
          ? '从已授权的 GitHub 账号选择仓库，克隆到本地空目录并记录基准提交；不执行仓库脚本、钩子或子模块，也不会推送。'
          : 'QuotaForge 只读取你选择的本地 Git 仓库；不会上传代码，也不会自动推送到远程。'
      }
      className="max-w-[600px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()} disabled={saving}>
            {saving
              ? source === 'github'
                ? '正在导入…'
                : '正在检查仓库…'
              : source === 'new'
                ? '创建并初始化项目'
                : source === 'github'
                  ? '导入 GitHub 仓库'
                  : '导入本地仓库'}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <ErrorState compact title="无法添加项目" message={error} />}

        <div>
          <div className="label">项目来源</div>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => selectSource('import')}
              className={clsx(
                'flex items-start gap-2.5 rounded-[6px] border px-3 py-2.5 text-left transition-colors',
                source === 'import' ? 'border-accent bg-accent-soft' : 'border-border bg-bg hover:border-border-strong',
              )}
            >
              <GitBranch size={15} className={clsx('mt-0.5 shrink-0', source === 'import' ? 'text-accent-strong' : 'text-text-faint')} />
              <span>
                <span className="block text-[12.5px] font-medium text-text">导入已有 Git 仓库</span>
                <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">从当前分支创建隔离工作区，不改写原有历史。</span>
              </span>
            </button>
            <button
              type="button"
              onClick={() => selectSource('new')}
              className={clsx(
                'flex items-start gap-2.5 rounded-[6px] border px-3 py-2.5 text-left transition-colors',
                source === 'new' ? 'border-accent bg-accent-soft' : 'border-border bg-bg hover:border-border-strong',
              )}
            >
              <FolderPlus size={15} className={clsx('mt-0.5 shrink-0', source === 'new' ? 'text-accent-strong' : 'text-text-faint')} />
              <span>
                <span className="block text-[12.5px] font-medium text-text">新建空项目</span>
                <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">目标目录必须为空或尚不存在，将初始化 Git 仓库。</span>
              </span>
            </button>
            <button
              type="button"
              onClick={() => selectSource('github')}
              className={clsx(
                'col-span-2 flex items-start gap-2.5 rounded-[6px] border px-3 py-2.5 text-left transition-colors',
                source === 'github' ? 'border-accent bg-accent-soft' : 'border-border bg-bg hover:border-border-strong',
              )}
            >
              <GitBranch size={15} className={clsx('mt-0.5 shrink-0', source === 'github' ? 'text-accent-strong' : 'text-text-faint')} />
              <span>
                <span className="block text-[12.5px] font-medium text-text">从 GitHub 导入</span>
                <span className="mt-0.5 block text-[11.5px] leading-relaxed text-text-muted">
                  使用已授权的 GitHub 账号选择仓库与分支，服务端复验权限后克隆到本地空目录。
                </span>
              </span>
            </button>
          </div>
        </div>

        {source === 'github' && (
          <div>
            <div className="label">GitHub 仓库</div>
            <GitHubImportFields
              selected={githubRepo}
              disabled={saving}
              onSelect={(repo) => {
                setGithubRepo(repo)
                setError(null)
                if (!repo) return
                const shortName = repo.fullName.split('/')[1] || repo.fullName
                if (!name.trim()) setName(shortName)
                if (!path.trim()) setPath(shortName)
                setBaseBranch((prev) => (prev.trim() ? prev : repo.defaultBranch))
              }}
            />
          </div>
        )}

        <div>
          <label className="label" htmlFor="project-path">
            {source === 'github' ? '导入目标文件夹' : '本地文件夹'} <span className="text-danger">*</span>
          </label>
          <div className="flex gap-2">
            <input
              id="project-path"
              className="input mono flex-1 text-[12px]"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="D:\Projects\my-app"
              spellCheck={false}
            />
            <button type="button" className="btn shrink-0" onClick={() => void chooseFolder()} title="使用系统文件夹选择器">
              <FolderOpen size={14} />
              选择文件夹
            </button>
          </div>
          <p className="hint">
            {pathHint ??
              (source === 'github'
                ? '相对名称会创建在工作区目录下；目标目录必须为空或尚不存在，已有非空目录会被拒绝且不会覆盖。'
                : isDesktop
                  ? '由 Windows 原生对话框选择，后端会验证目录、Git 状态与访问权限。'
                  : '开发预览环境无法调用原生选择器，可直接粘贴绝对路径。')}
          </p>
        </div>

        <div className="grid grid-cols-[1fr_220px] gap-3">
          <div>
            <label className="label" htmlFor="project-name">
              项目名称 <span className="text-danger">*</span>
            </label>
            <input id="project-name" className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：QuotaForge Desktop" maxLength={120} />
          </div>
          <div>
            <label className="label" htmlFor="project-team">
              协作团队
            </label>
            <select id="project-team" className="select" value={teamId} onChange={(e) => setTeamId(e.target.value ? Number(e.target.value) : '')}>
              <option value="">暂不关联</option>
              {teams.map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name}（{team.roles.length} 个角色）
                </option>
              ))}
            </select>
          </div>
        </div>
        {teams.find(team => team.id === teamId)?.roles.map(role => (
          <div key={role.id} className="hint">{role.name} · {role.account_label && role.model_name
            ? [role.account_label, role.model_name, role.account_status].join(' · ') : '未绑定'}</div>
        ))}
        {teams.length === 0 && <p className="-mt-2 text-[11.5px] text-text-faint">还没有团队。可以稍后在「AI 团队」中创建，再回来关联项目。</p>}

        <div>
          <label className="label" htmlFor="project-desc">
            项目说明
          </label>
          <textarea id="project-desc" className="textarea" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="这个项目要解决什么问题？" />
        </div>

        <div>
          <label className="label" htmlFor="project-branch">
            基准分支 {source === 'new' && <span className="font-normal text-text-faint">（新仓库默认 main）</span>}
          </label>
          <input
            id="project-branch"
            className="input mono text-[12px]"
            value={baseBranch}
            onChange={(e) => setBaseBranch(e.target.value)}
            placeholder={
              source === 'import'
                ? '留空自动读取仓库当前分支'
                : source === 'github'
                  ? '留空使用仓库默认分支'
                  : 'main'
            }
            spellCheck={false}
          />
          <p className="hint">
            {source === 'github'
              ? '服务端会重新校验仓库读取权限与该分支是否存在，并核对克隆后的 HEAD 提交。'
              : '所有任务的隔离分支从这里创建；只有经你批准的任务才会合并回这个分支。'}
          </p>
        </div>

        <div>
          <button type="button" className="text-[12px] font-medium text-text-muted underline-offset-2 hover:text-text hover:underline" onClick={() => setAdvanced((v) => !v)}>
            {advanced ? '收起高级目录与测试配置' : '高级：代码目录、资源目录与测试命令'}
          </button>
          {advanced && (
            <div className="mt-3 grid grid-cols-3 gap-3 rounded-[6px] border border-border bg-bg p-3">
              <div>
                <label className="label" htmlFor="project-codedir">
                  代码目录
                </label>
                <input id="project-codedir" className="input mono text-[12px]" value={codeDir} onChange={(e) => setCodeDir(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="project-artdir">
                  资源目录
                </label>
                <input id="project-artdir" className="input mono text-[12px]" value={artDir} onChange={(e) => setArtDir(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="project-testcmd">
                  默认测试命令
                </label>
                <input id="project-testcmd" className="input mono text-[12px]" value={testCommand} onChange={(e) => setTestCommand(e.target.value)} placeholder="可选" />
              </div>
            </div>
          )}
        </div>
      </div>
    </Modal>
  )
}
