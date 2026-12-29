import { useNavigate } from 'react-router-dom'
import { FolderKanban } from 'lucide-react'
import { Modal } from '../ui/Modal'
import { TaskEditDialog } from './TaskEditDialog'
import { useAppState } from '../../lib/store'
import { useProjects, useProjectTasks, useTasks, useTeams } from '../../lib/queries'

export function GlobalTaskDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { selectedProjectId, setSelectedProjectId, openGlobalDialog } = useAppState()
  const { data: projects = [] } = useProjects()
  const { data: teams = [] } = useTeams()
  const { data: allTasks = [] } = useTasks()
  const navigate = useNavigate()

  const project = projects.find((p) => p.id === selectedProjectId) ?? null
  const { data: projectTasks = [] } = useProjectTasks(open && project ? project.id : null)
  const team = project ? teams.find((t) => t.id === project.team_id) ?? null : null

  if (!open) return null

  if (!project) {
    return (
      <Modal
        open={open}
        onClose={onClose}
        title="新建任务"
        className="max-w-[440px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={onClose}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                onClose()
                openGlobalDialog('new-project')
              }}
            >
              添加本地项目
            </button>
          </>
        }
      >
        <div className="flex items-start gap-3 text-[12.5px] text-text-muted">
          <FolderKanban size={17} className="mt-0.5 shrink-0 text-text-faint" />
          <div>
            任务必须属于一个本地项目。请先在左侧项目列表或下方按钮选择 / 添加项目，然后回来创建任务。
            <button
              type="button"
              className="link mt-2 block text-[12.5px]"
              onClick={() => {
                onClose()
                navigate('/projects')
              }}
            >
              前往项目工作台
            </button>
          </div>
        </div>
      </Modal>
    )
  }

  if (!team) {
    return (
      <Modal
        open={open}
        onClose={onClose}
        title="新建任务"
        description={`项目「${project.name}」还没有关联团队，无法分配执行角色。`}
        className="max-w-[440px]"
        footer={
          <>
            <button type="button" className="btn btn-ghost" onClick={onClose}>
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                onClose()
                navigate('/team')
              }}
            >
              前往 AI 团队
            </button>
          </>
        }
      >
        <p className="text-[12.5px] leading-relaxed text-text-muted">
          请先在「AI 团队」创建团队，再到项目工作台的项目设置中把它关联到「{project.name}」。
        </p>
      </Modal>
    )
  }

  return (
    <TaskEditDialog
      open={open}
      onClose={onClose}
      projectId={project.id}
      roles={team.roles}
      allTasks={projectTasks.length ? projectTasks : allTasks.filter((t) => t.project_id === project.id)}
      onSaved={() => {
        setSelectedProjectId(project.id)
        navigate('/collab')
      }}
    />
  )
}
