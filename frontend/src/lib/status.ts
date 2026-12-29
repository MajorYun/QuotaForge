import type { TaskStatus } from './types'

export type Tone = 'neutral' | 'accent' | 'success' | 'danger' | 'warn' | 'info' | 'violet' | 'mock'

export interface StatusMeta {
  label: string
  tone: Tone
  hint: string
  active?: boolean
  terminal?: boolean
}

export const TASK_STATUS_META: Record<TaskStatus, StatusMeta> = {
  draft: { label: '待规划', tone: 'neutral', hint: '计划尚未确认，任务还不可执行' },
  pending: { label: '等待执行', tone: 'info', hint: '已排队，等待调度器分配执行资源' },
  running: { label: '执行中', tone: 'accent', hint: '智能体正在隔离工作区中执行', active: true },
  auditing: { label: '审计中', tone: 'violet', hint: '审计角色正在检查 diff 与测试结果', active: true },
  awaiting_approval: { label: '待审批', tone: 'warn', hint: '测试与审计已完成，等待人工批准合并' },
  rework: { label: '返工中', tone: 'warn', hint: '验证或审计未通过，已进入返工重试队列' },
  quota_exceeded: { label: '额度不足', tone: 'danger', hint: '绑定账号的额度不足，任务暂停等待恢复' },
  blocked: { label: '阻塞', tone: 'danger', hint: '授权过期、依赖失败或账号不可用，需处理阻塞原因' },
  paused: { label: '已暂停', tone: 'neutral', hint: '用户暂停，保留会话与隔离工作区' },
  done: { label: '已完成', tone: 'success', hint: '已批准并合并到基准分支', terminal: true },
  failed: { label: '失败', tone: 'danger', hint: '执行失败或重试次数已用尽', terminal: true },
  cancelled: { label: '已取消', tone: 'neutral', hint: '任务已取消', terminal: true },
}

export const TASK_STATUS_ORDER: TaskStatus[] = [
  'draft',
  'pending',
  'running',
  'auditing',
  'awaiting_approval',
  'rework',
  'quota_exceeded',
  'blocked',
  'paused',
  'done',
  'failed',
  'cancelled',
]

export const BOARD_COLUMNS: Array<{ key: string; label: string; statuses: TaskStatus[]; tone: Tone }> = [
  { key: 'queued', label: '待规划 · 待执行', statuses: ['draft', 'pending'], tone: 'info' },
  { key: 'running', label: '执行 / 审计', statuses: ['running', 'auditing'], tone: 'accent' },
  { key: 'approval', label: '待审批', statuses: ['awaiting_approval'], tone: 'warn' },
  { key: 'rework', label: '返工与阻塞', statuses: ['rework', 'blocked', 'paused', 'quota_exceeded'], tone: 'danger' },
  { key: 'closed', label: '已结束', statuses: ['done', 'failed', 'cancelled'], tone: 'neutral' },
]

export const ACCOUNT_STATUS_META: Record<string, StatusMeta> = {
  active: { label: '已连接', tone: 'success', hint: '最近一次连接检查通过' },
  unknown: { label: '待验证', tone: 'neutral', hint: '尚未检查连接，或凭据刚刚更新' },
  auth_expired: { label: '授权过期', tone: 'danger', hint: '登录态或凭据已失效，需要重新授权' },
  quota_exceeded: { label: '额度不足', tone: 'warn', hint: '剩余额度不足，相关任务已暂停' },
  unavailable: { label: '不可用', tone: 'danger', hint: '连接检查失败或服务不可达' },
  disabled: { label: '已停用', tone: 'neutral', hint: '账号已被停用，不参与调度' },
}

export const PROVIDER_STATUS_LABEL: Record<string, string> = {
  available: '连接正常',
  unknown: '尚未检查',
  unavailable: '不可用',
  auth_expired: '授权过期',
  error: '连接异常',
  disabled: '已停用',
}

export const AUTH_MODE_LABEL: Record<string, string> = {
  none: '无需认证',
  chatgpt_login: 'ChatGPT 官方登录',
  api_key: 'API Key',
  cli_login: 'CLI 官方登录',
}

export const REASONING_LABEL: Record<string, string> = {
  low: '低',
  medium: '中',
  high: '高',
  minimal: '极低',
  xhigh: '极高',
}

export const ACCOUNT_QUOTA_TYPE_LABEL: Record<string, string> = {
  subscription_credits: '订阅额度',
  api_billing: 'API 计费',
  credits: '积分额度',
  tokens: 'Token 额度',
  requests: '请求次数',
  unknown: '未声明',
  simulated: '模拟积分',
}
