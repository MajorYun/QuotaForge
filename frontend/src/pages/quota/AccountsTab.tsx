import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { AlertTriangle, CalendarClock, Coins, Plus, RefreshCw, Save, Sparkles, Timer, Trash2 } from 'lucide-react'
import { api, errorMessage } from '../../lib/api'
import { useAppState } from '../../lib/store'
import { countdownTo, creditBlocks, findCodexWindows, formatDateTime, formatPercent, sourceStateLabel, windowRemainingPercent } from '../../lib/quotaUtils'
import type { QuotaCenterAccount } from '../../lib/types'
import { formatNumber } from '../../lib/format'
import { BlockCard, FeatureStatusBadge, Note, SourceBadge, WindowCard } from './QuotaParts'

function AccountRow({
  account,
  selected,
  onSelect,
  now,
}: {
  account: QuotaCenterAccount
  selected: boolean
  onSelect: () => void
  now: Date
}) {
  const { fiveHour, weekly } = findCodexWindows(account)
  const credits = creditBlocks(account)
  return (
    <button
      type="button"
      onClick={onSelect}
      className={clsx(
        'flex w-full items-center gap-2 rounded-[7px] border px-2.5 py-2 text-left transition-colors',
        selected ? 'border-[color-mix(in_srgb,var(--accent)_60%,transparent)] bg-accent-soft' : 'border-border bg-bg-elev hover:border-border-strong hover:bg-bg-hover',
      )}
    >
      <span
        className={clsx(
          'h-2 w-2 shrink-0 rounded-full',
          account.is_mock ? 'bg-mock' : account.exhausted ? 'bg-danger' : account.unknown ? 'bg-text-faint' : 'bg-success',
        )}
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span className="truncate text-[12.5px] font-medium text-text">{account.label}</span>
          <span className="shrink-0 text-[10.5px] text-text-faint">{account.provider_name}</span>
        </div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-text-faint">
          {fiveHour && (
            <span>
              5h <span className="mono text-text-muted">{formatPercent(windowRemainingPercent(fiveHour))}</span>
            </span>
          )}
          {weekly && (
            <span>
              周 <span className="mono text-text-muted">{formatPercent(windowRemainingPercent(weekly))}</span>
            </span>
          )}
          {account.remaining !== null && !fiveHour && !weekly && (
            <span className="mono">{formatNumber(account.remaining)} {account.unit}</span>
          )}
          {credits.slice(0, 2).map((b) => (
            <span key={b.block_key} className="mono">
              {b.remaining !== null ? `${b.remaining} ${b.unit}` : '未知'}
            </span>
          ))}
          {account.low && <span className="text-warn">低额</span>}
          {account.expiring && <span className="text-warn">即将到期</span>}
          {account.exhausted && <span className="text-danger">已耗尽</span>}
        </div>
      </div>
      <SourceBadge state={account.source_state} />
    </button>
  )
}

export function AccountsTab({
  accounts,
  selectedAccount,
  setSelectedAccount,
  now,
}: {
  accounts: QuotaCenterAccount[]
  selectedAccount: number | null
  setSelectedAccount: (id: number | null) => void
  now: Date
}) {
  if (accounts.length === 0) {
    return <Note>还没有接入任何平台账号。请前往「平台与账号」添加账号，额度中心会按平台实际能力展示。</Note>
  }
  const current = accounts.find((a) => a.account_id === selectedAccount) ?? accounts[0]
  return (
    <div className="flex gap-3">
      {/* account list */}
      <div className="w-[260px] shrink-0 space-y-1.5">
        {accounts.map((a) => (
          <AccountRow key={a.account_id} account={a} selected={a.account_id === current.account_id} onSelect={() => setSelectedAccount(a.account_id)} now={now} />
        ))}
      </div>
      <div className="min-w-0 flex-1">
        <AccountDetail account={current} now={now} />
      </div>
    </div>
  )
}

function AccountDetail({ account, now }: { account: QuotaCenterAccount; now: Date }) {
  const queryClient = useQueryClient()
  const { toast, bumpWorkspaceRefresh } = useAppState()
  const [manualKey, setManualKey] = useState('')
  const [manualLabel, setManualLabel] = useState('')
  const [manualLimit, setManualLimit] = useState('')
  const [manualRemaining, setManualRemaining] = useState('')
  const [manualUnit, setManualUnit] = useState(account.unit || 'credits')
  const [manualExpires, setManualExpires] = useState('')
  const [saving, setSaving] = useState(false)

  const syncOne = useMutation({
    mutationFn: () => api.syncAccountQuota(account.account_id),
    onSuccess: (res) => {
      if (res.ok) toast('success', `已同步 ${account.label} 的额度`, res.message)
      else toast('warning', `${account.label} 未同步`, res.message || res.reason || '平台未返回额度数据')
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
    },
    onError: (err) => toast('error', '同步失败', errorMessage(err)),
  })

  const saveBlock = useMutation({
    mutationFn: () =>
      api.updateQuotaBlocks(
        account.account_id,
        {
          mode: 'merge',
          source: 'manual',
          blocks: [
            {
              block_key: manualKey.trim(),
              label: manualLabel.trim() || manualKey.trim(),
              kind: /credit|积分/i.test(manualKey + manualLabel) ? 'credits' : 'tokens',
              unit: manualUnit.trim() || 'credits',
              limit:
                manualLimit.trim() === '' ? null : Number(manualLimit),
              remaining:
                manualRemaining.trim() === '' ? null : Number(manualRemaining),
              expires_at: manualExpires.trim() || null,
            },
          ],
        },
      ),
    onSuccess: () => {
      toast('success', '已保存手动额度块', `账号 ${account.label} 的额度块已更新，来源标记为手动/官方设置`)
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
      setManualKey('')
      setManualLabel('')
      setManualLimit('')
      setManualRemaining('')
      setManualExpires('')
    },
    onError: (err) => toast('error', '保存手动额度失败', errorMessage(err)),
  })

  const deleteBlock = useMutation({
    mutationFn: (blockKey: string) =>
      api.updateQuotaBlocks(account.account_id, {
        mode: 'replace',
        source: 'manual',
        blocks: account.blocks
          .filter((b) => b.block_key !== blockKey && b.kind !== 'percent_window')
          .map((b) => ({
            block_key: b.block_key,
            kind: b.kind,
            label: b.label,
            unit: b.unit,
            limit: b.limit,
            used: b.used,
            remaining: b.remaining,
            remaining_percent: b.remaining_percent,
            window_minutes: b.window_minutes,
            resets_at: b.resets_at,
            expires_at: b.expires_at,
            source: 'manual',
            is_estimated: b.is_estimated,
            meta: b.meta,
          })),
      }),
    onSuccess: () => {
      toast('success', '已删除额度块')
      void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
    },
    onError: (err) => toast('error', '删除失败', errorMessage(err)),
  })

  const { fiveHour, weekly } = findCodexWindows(account)
  const hasCodex = account.provider_kind === 'codex'

  return (
    <div className="space-y-3">
      {/* header */}
      <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-border bg-bg-elev px-3 py-2.5">
        <span
          className={clsx(
            'flex h-8 w-8 items-center justify-center rounded-[7px]',
            account.is_mock ? 'bg-mock-soft text-mock' : hasCodex ? 'bg-accent-soft text-accent-strong' : account.provider_kind === 'workbuddy' ? 'bg-warn-soft text-warn' : 'bg-info-soft text-info',
          )}
        >
          {hasCodex ? <Sparkles size={15} /> : <Coins size={15} />}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[14px] font-semibold text-text">{account.label}</span>
            <SourceBadge state={account.source_state} />
            {account.is_mock && <span className="badge badge-mock">模拟平台</span>}
            {account.low && <span className="badge badge-warn">低额</span>}
            {account.expiring && <span className="badge badge-warn">即将到期</span>}
            {account.exhausted && <span className="badge badge-danger">已耗尽</span>}
          </div>
          <div className="mt-0.5 text-[11px] text-text-faint">
            {account.provider_name} · {account.status_detail || account.status} · 最近同步 {formatDateTime(account.last_sync_at)}
          </div>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => syncOne.mutate()}
          disabled={syncOne.isPending}
          title="调用后端同步该账号的官方额度"
        >
          <RefreshCw size={12} className={syncOne.isPending ? 'animate-spin' : ''} />
          同步此账号
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            bumpWorkspaceRefresh()
            void queryClient.invalidateQueries({ queryKey: ['quota-center'] })
          }}
          title="重新读取额度中心"
        >
          重新读取
        </button>
      </div>

      {account.last_sync_error && (
        <div className="flex items-start gap-1.5 rounded-[6px] border border-[color-mix(in_srgb,var(--warn)_35%,transparent)] bg-warn-soft px-2.5 py-2 text-[11.5px] text-warn">
          <AlertTriangle size={12} className="mt-0.5 shrink-0" />
          <span>最近一次同步失败：{account.last_sync_error}</span>
        </div>
      )}

      {/* source detail */}
      <div className="flex items-start gap-1.5 rounded-[6px] bg-bg-elev px-2.5 py-2 text-[11.5px] text-text-muted">
        <span className="shrink-0 font-medium text-text">来源状态：{sourceStateLabel(account.source_state)}</span>
        <span className="text-border-strong">·</span>
        <span className="min-w-0 flex-1">{account.source_detail}</span>
      </div>

      {/* windows */}
      {(account.windows.length > 0 || hasCodex) && (
        <section>
          <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
            <Timer size={11} />
            订阅窗口
          </div>
          {hasCodex ? (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              <WindowCard w={fiveHour} now={now} label="5 小时窗口" />
              <WindowCard w={weekly} now={now} label="每周窗口" />
              {account.windows
                .filter((w) => w.key !== '5h' && w.key !== 'weekly' && w !== fiveHour && w !== weekly)
                .map((w) => (
                  <WindowCard key={w.key} w={w} now={now} label={w.label} />
                ))}
            </div>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {account.windows.map((w) => (
                <WindowCard key={w.key} w={w} now={now} label={w.label} />
              ))}
            </div>
          )}
          {hasCodex && account.windows.length === 0 && (
            <div className="mt-1.5 text-[11px] text-text-faint">
              Codex 账号支持窗口查询，但后端尚未收到官方上报（remaining_percent 为 null）。点击「同步此账号」触发官方额度查询后即可显示。
            </div>
          )}
        </section>
      )}

      {/* blocks */}
      <section>
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-faint">
          <Coins size={11} />
          额度块（{account.blocks.length}）
        </div>
        {account.blocks.length === 0 ? (
          <Note>
            {account.provider_kind === 'workbuddy'
              ? 'WorkBuddy 平台不提供额度实时查询接口，后端没有该账号的额度块。你可以在下方手动记录积分块（如“积分余额”“积分包”），手动记录的来源会如实标注。'
              : '后端尚未获得该账号的额度块。可以点击「同步此账号」或手动记录额度块。'}
          </Note>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2">
            {account.blocks.map((b) => (
              <div key={b.block_key} className="group relative">
                <BlockCard block={b} now={now} />
                {b.kind !== 'percent_window' && (
                  <button
                    type="button"
                    className="btn btn-icon absolute right-1.5 top-1.5 h-5 w-5 opacity-0 transition-opacity hover:text-danger group-hover:opacity-100 focus:opacity-100"
                    title="删除该手动额度块"
                    aria-label={`删除额度块 ${b.label}`}
                    onClick={() => {
                      if (window.confirm(`确认删除额度块「${b.label}」？`)) deleteBlock.mutate(b.block_key)
                    }}
                  >
                    <Trash2 size={11} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* manual block editor */}
      <section className="rounded-[8px] border border-border bg-bg-elev p-3">
        <div className="mb-2 flex items-center gap-1.5 text-[12px] font-medium text-text">
          <Plus size={13} className="text-accent-strong" />
          手动记录 / 覆盖额度块
        </div>
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          <label className="block text-[11px] text-text-faint">
            标识（block_key）
            <input className="input mt-1 h-7 text-[12px]" placeholder="如 workbuddy-credits" value={manualKey} onChange={(e) => setManualKey(e.target.value)} />
          </label>
          <label className="block text-[11px] text-text-faint">
            显示名称
            <input className="input mt-1 h-7 text-[12px]" placeholder="如 积分余额" value={manualLabel} onChange={(e) => setManualLabel(e.target.value)} />
          </label>
          <label className="block text-[11px] text-text-faint">
            单位
            <input className="input mt-1 h-7 text-[12px]" placeholder="credits" value={manualUnit} onChange={(e) => setManualUnit(e.target.value)} />
          </label>
          <label className="block text-[11px] text-text-faint">
            总额上限（留空=未知）
            <input className="input mt-1 h-7 text-[12px]" inputMode="decimal" placeholder="如 500" value={manualLimit} onChange={(e) => setManualLimit(e.target.value)} />
          </label>
          <label className="block text-[11px] text-text-faint">
            剩余（留空=未知）
            <input className="input mt-1 h-7 text-[12px]" inputMode="decimal" placeholder="如 320" value={manualRemaining} onChange={(e) => setManualRemaining(e.target.value)} />
          </label>
          <label className="block text-[11px] text-text-faint">
            到期时间（可选，ISO）
            <input type="datetime-local" className="input mt-1 h-7 text-[12px]" value={manualExpires} onChange={(e) => setManualExpires(e.target.value)} />
          </label>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={saveBlock.isPending || !manualKey.trim()}
            onClick={() => saveBlock.mutate()}
          >
            <Save size={12} />
            保存额度块
          </button>
          <span className="text-[10.5px] text-text-faint">
            通过后端 PUT /api/accounts/{'{id}'}/quota/blocks 写入；手动写入的块来源为「官方/手动设置」，不会伪造成平台上报。
          </span>
        </div>
      </section>

      {/* other metadata */}
      <section className="grid gap-2 sm:grid-cols-3">
        <div className="rounded-[7px] border border-border bg-bg-elev px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">最近 30 天记录</div>
          <div className="mono mt-0.5 text-[14px] font-semibold text-text">{account.recent_records}</div>
        </div>
        <div className="rounded-[7px] border border-border bg-bg-elev px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">绑定模型</div>
          <div className="mt-0.5 truncate text-[12px] text-text" title={account.models.map((m) => m.display_name || m.model_key).join('、')}>
            {account.models.length ? account.models.map((m) => m.display_name || m.model_key).join('、') : '无'}
          </div>
        </div>
        <div className="rounded-[7px] border border-border bg-bg-elev px-2.5 py-2">
          <div className="text-[10.5px] text-text-faint">下次重置 / 到期</div>
          <div className="mt-0.5 text-[12px] text-text">
            {account.next_reset_at ? countdownTo(account.next_reset_at, now) || '即将重置' : '—'}
            {account.next_expiry_at ? ` / ${countdownTo(account.next_expiry_at, now) || '已到期'}` : ''}
          </div>
        </div>
      </section>
    </div>
  )
}
