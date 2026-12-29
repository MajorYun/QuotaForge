import { CheckCircle2, XCircle } from 'lucide-react'
import type { QuotaPlatformSummary } from '../../lib/types'
import { FeatureStatusBadge, WindowCard } from './QuotaParts'
import { useNow } from '../../lib/hooks'

const FEATURES: Array<{ key: keyof QuotaPlatformSummary['feature_status']; label: string; hint: string }> = [
  { key: 'windows', label: '窗口额度', hint: '如 5 小时 / 每周窗口的剩余百分比与重置时间' },
  { key: 'credit_balance', label: '积分余额', hint: '剩余 / 已消耗积分' },
  { key: 'reset_rights', label: '重置权益', hint: '可用重置次数等权益' },
  { key: 'credit_packs', label: '积分包', hint: '购买的积分包明细' },
  { key: 'credit_expiry', label: '积分到期', hint: '积分或积分包的到期时间' },
  { key: 'free_model_quota', label: '免费模型额度', hint: '免费模型的额度与用量' },
  { key: 'subscription_tier', label: '订阅档位', hint: '当前订阅计划档位' },
]

export function PlatformsTab({ platforms }: { platforms: QuotaPlatformSummary[] }) {
  const now = useNow(30000)
  if (platforms.length === 0) {
    return <div className="text-[12px] text-text-muted">还没有平台。请前往「平台与账号」添加平台。</div>
  }
  return (
    <div className="space-y-3">
      <div className="text-[11.5px] leading-relaxed text-text-muted">
        平台能力矩阵来自后端各适配器声明的真实能力：<span className="font-medium text-success">支持</span> 表示后端可查询该能力；
        <span className="font-medium text-mock">模拟</span> 表示模拟平台的演示数据；
        <span className="font-medium">不支持</span> 表示平台不提供该能力，UI 不会伪造对应数值。
      </div>
      {platforms.map((p) => (
        <section key={p.id} className="rounded-[9px] border border-border bg-bg-elev">
          <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-[6px] bg-accent-soft text-[11px] font-semibold text-accent-strong">
              {p.display_name.slice(0, 1)}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[13px] font-semibold text-text">{p.display_name}</span>
                <span className="mono text-[10.5px] text-text-faint">{p.kind}</span>
                {p.is_mock && <span className="badge badge-mock">模拟平台</span>}
                {p.plan_type && <span className="badge badge-info">档位 {p.plan_type}</span>}
              </div>
              <div className="mt-0.5 text-[11px] text-text-faint">
                {p.account_count} 个账号 · {p.enabled ? '已启用' : '未启用'} · 最近同步 {p.last_sync_at ? new Date(p.last_sync_at).toLocaleString('zh-CN', { hour12: false }) : '—'}
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5 text-[11px]">
              <span className="flex items-center gap-1 text-text-muted">
                {p.get_usage_supported ? <CheckCircle2 size={12} className="text-success" /> : <XCircle size={12} className="text-text-faint" />}
                额度查询 {p.get_usage_supported ? '可用' : '不可用'}
              </span>
            </div>
          </div>

          <div className="px-3 py-2.5">
            <div className="mb-2 grid gap-1.5 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-7">
              {FEATURES.map((f) => (
                <div key={f.key} className="flex items-center justify-between gap-1 rounded-[6px] border border-border bg-bg px-2 py-1.5" title={f.hint}>
                  <span className="truncate text-[11px] text-text-muted">{f.label}</span>
                  <FeatureStatusBadge value={p.feature_status[f.key]} />
                </div>
              ))}
            </div>
            {p.feature_note && <div className="mb-2 text-[11px] leading-relaxed text-text-faint">{p.feature_note}</div>}
            {p.windows.length > 0 && (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {p.windows.map((w) => (
                  <WindowCard key={w.key} w={w} now={now} label={w.label} />
                ))}
              </div>
            )}
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-text-faint">
              <span>历史记录 {p.records_total} 条</span>
              <span>最近记录 {p.total_recent_records} 条</span>
              <span>状态：{p.status_detail || p.status}</span>
            </div>
          </div>
        </section>
      ))}
    </div>
  )
}
