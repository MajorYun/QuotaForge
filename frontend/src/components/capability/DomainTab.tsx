import { CheckCircle2, MinusCircle, ShieldCheck, Wrench } from 'lucide-react'
import clsx from 'clsx'
import type { Expert, ExpertCategory, ExpertToolKey } from '../../lib/types'
import { REASONING_LABEL } from '../../lib/status'
import { StateBadge } from './common'

export function DomainTab({
  expert,
  categories,
  tools,
}: {
  expert: Expert
  categories: ExpertCategory[]
  tools: ExpertToolKey[]
}) {
  const selectedCats = categories.filter((c) => expert.categories.includes(c.key))
  const knownTools = new Map(tools.map((t) => [t.key, t]))
  const mcpRefs = expert.allowed_tools.filter((t) => t.startsWith('mcp:'))
  const otherTools = expert.allowed_tools.filter((t) => !t.startsWith('mcp:'))

  return (
    <div className="space-y-4 p-4">
      <section>
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.06em] text-text-faint">领域分类</h3>
        <div className="flex flex-wrap gap-1.5">
          {selectedCats.length === 0 ? (
            <span className="text-[12px] text-text-muted">未分配分类</span>
          ) : (
            selectedCats.map((c) => (
              <span key={c.key} className="badge badge-accent" title={c.description}>
                {c.label}
                <span className="mono text-[10px] opacity-70">{c.key}</span>
              </span>
            ))
          )}
        </div>
        {selectedCats.some((c) => !c.has_template) && (
          <div className="mt-2 space-y-1">
            {selectedCats
              .filter((c) => !c.has_template)
              .map((c) => (
                <div key={c.key} className="rounded-[6px] border border-dashed border-border px-2.5 py-1.5 text-[11.5px] leading-relaxed text-text-muted">
                  {c.note}
                </div>
              ))}
          </div>
        )}
      </section>

      <section>
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.06em] text-text-faint">工具权限（allowed_tools）</h3>
        {expert.allowed_tools.length === 0 ? (
          <div className="text-[12px] text-text-muted">未配置任何工具权限：该专家不能读取文件、运行命令或调用外部工具。</div>
        ) : (
          <div className="overflow-hidden rounded-[7px] border border-border">
            <table className="qf-table">
              <thead>
                <tr>
                  <th className="w-[140px]">状态</th>
                  <th>工具</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                {otherTools.map((key) => {
                  const meta = knownTools.get(key)
                  return (
                    <tr key={key}>
                      <td>
                        <StateBadge tone="success" icon={CheckCircle2}>
                          允许
                        </StateBadge>
                      </td>
                      <td className="mono text-text">{meta?.label ?? key}</td>
                      <td className="text-text-muted">{meta?.description ?? (meta ? '' : '未在内置词表中声明的工具名（原样保留）')}</td>
                    </tr>
                  )
                })}
                {mcpRefs.map((key) => (
                  <tr key={key}>
                    <td>
                      <StateBadge tone={expert.mcp_servers?.includes(key.split(':')[1]) ? 'success' : 'warn'} icon={Wrench}>
                        MCP
                      </StateBadge>
                    </td>
                    <td className="mono text-text">{key}</td>
                    <td className="text-text-muted">
                      绑定 MCP 服务器；仅在 MCP 服务器完成真实握手且启用后生效
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="hint">权限由后端在执行链路中强制校验；前端只展示角色配置，不放行任何越权操作。</p>
      </section>

      <section>
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.06em] text-text-faint">运行参数</h3>
        <div className="grid gap-2 sm:grid-cols-3">
          <Field label="推理强度" value={REASONING_LABEL[expert.reasoning_level] ?? expert.reasoning_level} />
          <Field label="预算上限" value={expert.budget_limit === null ? '不限制' : String(expert.budget_limit)} />
          <Field label="最大并发" value={String(expert.max_concurrency)} />
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-[0.06em] text-text-faint">原始权限对象</h3>
        <pre className="mono max-h-[180px] overflow-auto rounded-[6px] border border-border bg-code-bg p-2.5 text-[11px] leading-relaxed text-text-muted">
          {JSON.stringify(expert.permissions ?? {}, null, 2)}
        </pre>
        <div className="mt-2 flex items-start gap-1.5 text-[11.5px] leading-relaxed text-text-faint">
          <ShieldCheck size={12} className="mt-0.5 shrink-0" />
          <span>
            分类键写入 <span className="mono">permissions.category</span>；其余权限字段（如 edit_files / run_commands / can_approve）由后端任务链路读取并强制校验。
          </span>
        </div>
      </section>
    </div>
  )
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2">
      <div className="text-[10.5px] uppercase tracking-[0.06em] text-text-faint">{label}</div>
      <div className="mt-0.5 text-[12.5px] font-medium text-text">{value}</div>
    </div>
  )
}

export function ToolMatrix({ tools }: { tools: ExpertToolKey[] }) {
  return (
    <div className="grid gap-1.5 sm:grid-cols-2">
      {tools.map((t) => (
        <div key={t.key} className="flex items-start gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-1.5">
          <CheckCircle2 size={12} className="mt-0.5 shrink-0 text-success" />
          <div className="min-w-0">
            <div className="text-[12px] font-medium text-text">
              {t.label} <span className="mono text-[10.5px] font-normal text-text-faint">{t.key}</span>
            </div>
            <div className="text-[11px] leading-relaxed text-text-muted">{t.description}</div>
          </div>
        </div>
      ))}
      <div className="flex items-start gap-2 rounded-[6px] border border-dashed border-border px-2.5 py-1.5 text-[11.5px] leading-relaxed text-text-faint">
        <MinusCircle size={12} className="mt-0.5 shrink-0" />
        工具词表来自后端 <span className="mono">/api/experts/categories</span>；模板中出现的其它工具名（write_tests 等）原样保留，不做静默丢弃。
      </div>
    </div>
  )
}

export function ExpertStatusDot({ active }: { active: boolean }) {
  return <span className={clsx('inline-block h-[5px] w-[5px] rounded-full', active ? 'bg-accent' : 'bg-text-faint opacity-50')} />
}
