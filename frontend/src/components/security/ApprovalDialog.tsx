import { useEffect, useState } from 'react'
import { CheckCircle2, ShieldAlert, ShieldQuestion } from 'lucide-react'
import { Modal } from '../ui/Modal'
import type { SecurityApprovalCreate } from '../../lib/types'

/** Actions the backend's approval policy knows about; the real list comes from GET /api/security/approvals. */
export const FALLBACK_APPROVAL_ACTIONS = ['source.enable', 'mcp.enable', 'extension.install', 'tool.run']

export const APPROVAL_ACTION_META: Record<string, { label: string; risk: string; defaultPermission: string; defaultReason: string }> = {
  'source.enable': {
    label: '启用未审核来源（source.enable）',
    risk: 'medium',
    defaultPermission: '允许启用绑定的来源（权限范围内）',
    defaultReason: '来源尚未审核通过或状态未知，需要在人工审批后启用',
  },
  'mcp.enable': {
    label: '启用 MCP 服务器（mcp.enable）',
    risk: 'medium',
    defaultPermission: '允许启用该 MCP 服务器并注入任务',
    defaultReason: 'MCP 服务器启用需要人工确认风险',
  },
  'extension.install': {
    label: '安装扩展（extension.install）',
    risk: 'high',
    defaultPermission: '允许安装该扩展及其依赖',
    defaultReason: '安装会引入新的代码、依赖与权限声明，来源须已审核',
  },
  'tool.run': {
    label: '运行工具（tool.run）',
    risk: 'medium',
    defaultPermission: '允许执行该工具 / 命令',
    defaultReason: '工具调用需要人工确认影响范围',
  },
}

export const APPROVAL_SCOPES: Array<{ key: string; label: string; hint: string }> = [
  { key: 'global', label: '全局（global）', hint: '对所有匹配目标生效' },
  { key: 'project', label: '项目级（project）', hint: '仅在所选项目 / 任务范围内生效' },
  { key: 'task', label: '任务级（task）', hint: '仅在当前任务内生效' },
]

export const APPROVAL_RISKS: Array<{ key: string; label: string }> = [
  { key: 'low', label: '低' },
  { key: 'medium', label: '中' },
  { key: 'high', label: '高' },
]

export function ApprovalDialog({
  open,
  onClose,
  onSubmit,
  submitting,
  actions,
  currentTaskId,
}: {
  open: boolean
  onClose: () => void
  onSubmit: (payload: SecurityApprovalCreate) => void
  submitting: boolean
  /** Action list reported by the backend (`actions` in GET /api/security/approvals). */
  actions: string[]
  currentTaskId: number | null
}) {
  const availableActions = actions.length > 0 ? actions : FALLBACK_APPROVAL_ACTIONS
  const [action, setAction] = useState(availableActions[0] ?? 'source.enable')
  const [target, setTarget] = useState('')
  const [taskNumber, setTaskNumber] = useState('')
  const [scope, setScope] = useState('global')
  const [risk, setRisk] = useState('medium')
  const [requestedPermission, setRequestedPermission] = useState('')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')

  // Reset the form whenever the dialog opens; the first action / risk follow the backend list.
  useEffect(() => {
    if (!open) return
    const first = availableActions[0] ?? 'source.enable'
    const meta = APPROVAL_ACTION_META[first]
    setAction(first)
    setTarget('')
    setTaskNumber(String(currentTaskId ?? ''))
    setScope('global')
    setRisk(meta?.risk ?? 'medium')
    setRequestedPermission(meta?.defaultPermission ?? '')
    setReason(meta?.defaultReason ?? '')
    setError('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const chooseAction = (next: string) => {
    setAction(next)
    setScope(next === 'tool.run' ? 'task' : 'global')
    const meta = APPROVAL_ACTION_META[next]
    if (meta) {
      setRisk(meta.risk)
      setRequestedPermission(meta.defaultPermission)
      setReason(meta.defaultReason)
    }
  }

  const meta = APPROVAL_ACTION_META[action]

  const submit = () => {
    if (!target.trim()) {
      setError('请填写审批对象（target）：例如来源名称、MCP 服务器名、扩展包名或命令')
      return
    }
    if (scope === 'task' && !/^[1-9]\d*$/.test(taskNumber)) {
      setError('请填写任务编号')
      return
    }
    if (!availableActions.includes(action)) {
      setError('操作类型不在后端允许的审批动作列表中')
      return
    }
    setError('')
    onSubmit({
      action,
      target: target.trim(),
      scope: scope === 'task' ? `task:${taskNumber}` : scope,
      risk,
      requested_permission: requestedPermission.trim(),
      reason: reason.trim(),
    })
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="操作审批"
      description="提交后由后端创建「待批准」审批记录（POST /api/security/approvals）。后端在启用来源 / MCP 服务器等动作时只承认 approved 且未过期的审批，并按 (action, target, scope) 精确匹配。"
      className="max-w-[600px]"
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={submitting}>
            关闭
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={submit}
            disabled={submitting}
            title="创建待批准审批；批准 / 拒绝在安全中心「待处理审批」中进行，由后端策略判定是否放行"
          >
            <CheckCircle2 size={13} />
            {submitting ? '提交中…' : '提交审批申请'}
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <div className="flex items-start gap-2 rounded-[7px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-text">
          <ShieldAlert size={14} className="mt-0.5 shrink-0 text-warn" />
          <div>
            <span className="font-medium">审批由后端策略判定，不能只凭提交放行。</span>
            <span className="text-text-muted">
              提交只会生成 <span className="mono">pending</span> 审批；需在「待处理审批」中批准，后端才会在对应动作中放行
              <span className="mono"> (action, target, scope) </span>匹配且未过期的记录。
            </span>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="approval-action">
              审批动作（action）
            </label>
            <select id="approval-action" className="select mt-1 h-8 text-[12px]" value={action} onChange={(e) => chooseAction(e.target.value)}>
              {availableActions.map((key) => (
                <option key={key} value={key}>
                  {APPROVAL_ACTION_META[key]?.label ?? key}
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-text-faint">可选动作来自后端 GET /api/security/approvals</p>
          </div>
          <div>
            <label className="label" htmlFor="approval-risk">
              风险等级（risk）
            </label>
            <select id="approval-risk" className="select mt-1 h-8 text-[12px]" value={risk} onChange={(e) => setRisk(e.target.value)}>
              {APPROVAL_RISKS.map((r) => (
                <option key={r.key} value={r.key}>
                  {r.label}（{r.key}）
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label className="label" htmlFor="approval-subject">
            审批对象（target） <span className="text-danger">*</span>
          </label>
          <input
            id="approval-subject"
            className="input mono mt-1 h-8 text-[12px]"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            placeholder={action === 'tool.run' ? 'mcp:服务器名:工具名 或 connector:github.repo.get' : '例如 github.com/unknown-dev/mcp-bridge'}
            autoComplete="off"
            aria-invalid={!!error && !target.trim()}
            aria-describedby={error ? 'approval-error' : undefined}
          />
          <p className="mt-1 text-[11px] text-text-faint">
            后端按 (action, target, scope) 精确匹配，请与要放行的目标一致（如绑定的来源名称或 MCP 服务器名）。
          </p>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="approval-scope">
              生效范围（scope）
            </label>
            <select id="approval-scope" className="select mt-1 h-8 text-[12px]" value={scope} onChange={(e) => setScope(e.target.value)}>
              {APPROVAL_SCOPES.filter((s) => s.key === 'global' || (action === 'tool.run' && s.key === 'task')).map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}
                </option>
              ))}
            </select>
            {scope === 'task' && <input className="input mt-1" aria-label="任务编号" inputMode="numeric"
              value={taskNumber} placeholder="任务编号（数字）" onChange={(e) => setTaskNumber(e.target.value.trim())} />}
            <p className="mt-1 text-[11px] text-text-faint">{APPROVAL_SCOPES.find((s) => s.key === scope)?.hint}</p>
          </div>
          <div>
            <label className="label" htmlFor="approval-permission">
              申请权限范围（requested_permission）
            </label>
            <input
              id="approval-permission"
              className="input mono mt-1 h-8 text-[12px]"
              value={requestedPermission}
              onChange={(e) => setRequestedPermission(e.target.value)}
              autoComplete="off"
            />
          </div>
        </div>

        <div>
          <label className="label" htmlFor="approval-detail">
            申请原因与影响（reason）
          </label>
          <textarea
            id="approval-detail"
            className="textarea mt-1 min-h-[56px] text-[12px]"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="说明为什么需要这次操作、影响哪些文件 / 服务 / 凭据"
          />
        </div>

        {meta && (
          <p className="text-[11px] leading-relaxed text-text-faint">
            已选动作默认风险：{APPROVAL_RISKS.find((r) => r.key === meta.risk)?.label ?? meta.risk}；原因写入审计日志前会由后端脱敏（<span className="mono">redact()</span>）。
          </p>
        )}

        {error && (
          <p
            id="approval-error"
            role="alert"
            className="flex items-center gap-1.5 rounded-[6px] border border-[color-mix(in_srgb,var(--danger)_32%,transparent)] bg-danger-soft px-2.5 py-2 text-[11.5px] text-danger"
          >
            <ShieldQuestion size={12} />
            {error}
          </p>
        )}
      </div>
    </Modal>
  )
}
