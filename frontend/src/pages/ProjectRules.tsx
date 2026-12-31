import { FileCode2 } from 'lucide-react'
import { useAppState } from '../lib/store'
import { useProject, useTeams } from '../lib/queries'
import { EmptyState } from '../components/ui/primitives'

export function ProjectRules() {
  const { selectedProjectId } = useAppState()
  const { data: project, isLoading } = useProject(selectedProjectId)
  const { data: teams = [] } = useTeams()
  const team = teams.find((t) => t.id === (project?.team_id ?? -1)) ?? null
  if (selectedProjectId === null) {
    return <EmptyState icon={<FileCode2 size={19} />} title="尚未选择项目" description="在左侧选择一个本地项目后可查看项目规则。" className="!py-6" />
  }
  if (isLoading) return <div className="text-[12px] text-text-muted">正在读取项目信息…</div>
  if (!project) return <div className="text-[12px] text-text-muted">项目不存在或已被移除。</div>
  const rows: Array<[string, string]> = [
    ['项目路径', project.path],
    ['基准分支', `${project.base_branch} @ ${project.base_commit.slice(0, 10)}`],
    ['代码目录', project.code_dir],
    ['资源目录', project.art_dir],
    ['测试命令', project.test_command || '未配置'],
    ['绑定团队', team ? `${team.name}（${team.roles.length} 个角色）` : project.team_name ?? '未绑定'],
    ['允许写入的路径', '在任务中设置允许路径，执行前与专家工作范围核对。外部工具还需独立隔离。'],
    ['命令执行', '项目验证命令受程序白名单和参数检查约束。此规则不覆盖终端或外部 CLI。'],
  ]
  return (
    <div className="overflow-hidden rounded-[8px] border border-border bg-bg-elev">
      <table className="qf-table">
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <td className="w-[150px] text-text-muted">{k}</td>
              <td className="mono break-all text-text">{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
