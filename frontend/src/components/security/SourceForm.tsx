import type { SecuritySourceCreate } from '../../lib/types'

/** Permission keys suggested by the security centre (free-form entries are also accepted by the backend). */
export const PERMISSION_PRESETS: Array<{ key: string; label: string; description: string }> = [
  { key: 'files.read', label: '读取文件', description: '读取项目或工作区中的文件内容' },
  { key: 'files.write', label: '写入文件', description: '在 allowed_paths 内创建或修改文件' },
  { key: 'network.read', label: '网络读取', description: '向外部 HTTP/HTTPS 服务发起请求' },
  { key: 'network.write', label: '网络写入', description: '向外部服务提交数据（POST/PUT 等）' },
  { key: 'commands.run', label: '执行命令', description: '通过只读守卫白名单执行命令' },
  { key: 'connectors.use', label: '调用外部连接器', description: '调用 GitHub / 浏览器 / 数据库等连接器' },
  { key: 'credentials.read', label: '读取凭据', description: '读取保险箱中的账号凭据或 API Key' },
  { key: 'project.scope', label: '项目范围', description: '仅限指定项目与任务目录内操作' },
  { key: 'sensitive.approve', label: '敏感操作审批', description: '删除、发布、合并等敏感操作需要人工审批' },
]

export interface SourceFormValues {
  name: string
  kind: string
  url: string
  publisher: string
  version: string
  commit: string
  checksum: string
  signature: string
  note: string
  dependencies: string
  permissions: string[]
  customPermission: string
  locked: boolean
  pinned_version: string
}

export function emptySourceForm(): SourceFormValues {
  return {
    name: '',
    kind: 'extension',
    url: '',
    publisher: '',
    version: '',
    commit: '',
    checksum: '',
    signature: '',
    note: '',
    dependencies: '',
    permissions: [],
    customPermission: '',
    locked: false,
    pinned_version: '',
  }
}

export const SOURCE_KINDS: Array<{ key: string; label: string }> = [
  { key: 'extension', label: '扩展' },
  { key: 'skill', label: 'Skill 技能包' },
  { key: 'connector', label: '连接器' },
  { key: 'mcp', label: 'MCP 服务器' },
  { key: 'plugin', label: '插件' },
]

export function sourceKindLabel(kind: string): string {
  return SOURCE_KINDS.find((k) => k.key === kind)?.label ?? kind
}

export function toSourcePayload(values: SourceFormValues): SecuritySourceCreate {
  return {
    name: values.name.trim(),
    kind: values.kind,
    url: values.url.trim(),
    publisher: values.publisher.trim(),
    version: values.version.trim(),
    commit: values.commit.trim(),
    checksum: values.checksum.trim(),
    signature: values.signature.trim(),
    note: values.note.trim(),
    dependencies: values.dependencies
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean),
    permissions: values.permissions,
    locked: values.locked,
    pinned_version: values.pinned_version.trim(),
    review_state: 'pending',
  }
}

export function SourceForm({
  values,
  onChange,
  disabled = false,
}: {
  values: SourceFormValues
  onChange: (next: SourceFormValues) => void
  disabled?: boolean
}) {
  const set = <K extends keyof SourceFormValues>(key: K, value: SourceFormValues[K]) => onChange({ ...values, [key]: value })
  const nameInvalid = values.name.trim() === ''
  const togglePermission = (key: string) => {
    const has = values.permissions.includes(key)
    set('permissions', has ? values.permissions.filter((p) => p !== key) : [...values.permissions, key])
  }
  const addCustom = () => {
    const key = values.customPermission.trim()
    if (!key) return
    if (!values.permissions.includes(key)) set('permissions', [...values.permissions, key])
    set('customPermission', '')
  }

  return (
    <div className="space-y-3.5">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="source-name">
            来源名称 <span className="text-danger">*</span>
          </label>
          <input
            id="source-name"
            className="input mono mt-1 h-8 text-[12px]"
            value={values.name}
            onChange={(e) => set('name', e.target.value)}
            placeholder="例如 github.com/acme/plugin"
            aria-invalid={nameInvalid}
            aria-describedby={nameInvalid ? 'source-name-error' : undefined}
            disabled={disabled}
            autoComplete="off"
          />
          {nameInvalid && (
            <p id="source-name-error" role="alert" className="mt-1 text-[11px] text-danger">
              请填写来源名称，用于审计与白名单标识（不可与已有来源重名）。
            </p>
          )}
        </div>
        <div>
          <label className="label" htmlFor="source-kind">
            类型
          </label>
          <select id="source-kind" className="select mt-1 h-8 text-[12px]" value={values.kind} onChange={(e) => set('kind', e.target.value)} disabled={disabled}>
            {SOURCE_KINDS.map((k) => (
              <option key={k.key} value={k.key}>
                {k.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label className="label" htmlFor="source-url">
          来源仓库 / 发布地址
        </label>
        <input
          id="source-url"
          className="input mono mt-1 h-8 text-[12px]"
          value={values.url}
          onChange={(e) => set('url', e.target.value)}
          placeholder="https://github.com/owner/repo 或本地路径"
          disabled={disabled}
          autoComplete="off"
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label className="label" htmlFor="source-publisher">
            发布者
          </label>
          <input id="source-publisher" className="input mt-1 h-8 text-[12px]" value={values.publisher} onChange={(e) => set('publisher', e.target.value)} placeholder="owner / 组织名" disabled={disabled} />
        </div>
        <div>
          <label className="label" htmlFor="source-version">
            版本
          </label>
          <input id="source-version" className="input mono mt-1 h-8 text-[12px]" value={values.version} onChange={(e) => set('version', e.target.value)} placeholder="1.2.0" disabled={disabled} />
        </div>
        <div>
          <label className="label" htmlFor="source-commit">
            Commit
          </label>
          <input id="source-commit" className="input mono mt-1 h-8 text-[12px]" value={values.commit} onChange={(e) => set('commit', e.target.value)} placeholder="40 位或短 SHA" disabled={disabled} />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="source-checksum">
            校验值（SHA-256）
          </label>
          <input id="source-checksum" className="input mono mt-1 h-8 text-[12px]" value={values.checksum} onChange={(e) => set('checksum', e.target.value)} placeholder="可选；未知时留空" disabled={disabled} />
        </div>
        <div>
          <label className="label" htmlFor="source-signature">
            签名
          </label>
          <input id="source-signature" className="input mono mt-1 h-8 text-[12px]" value={values.signature} onChange={(e) => set('signature', e.target.value)} placeholder="远程 ZIP 的 Ed25519 签名（Base64）" disabled={disabled} />
        </div>
      </div>

      <div>
        <label className="label" htmlFor="source-deps">
          依赖列表（每行一个或以逗号分隔）
        </label>
        <textarea
          id="source-deps"
          className="textarea mono mt-1 min-h-[56px] text-[12px]"
          value={values.dependencies}
          onChange={(e) => set('dependencies', e.target.value)}
          placeholder={'npm:express@4.18\npypi:requests>=2.31'}
          disabled={disabled}
        />
      </div>

      <div>
        <div className="label">声明的权限</div>
        <div className="mt-1.5 grid gap-1.5 sm:grid-cols-2">
          {PERMISSION_PRESETS.map((p) => {
            const checked = values.permissions.includes(p.key)
            return (
              <label
                key={p.key}
                className="flex cursor-pointer items-start gap-2 rounded-[6px] border border-border bg-bg-elev2 px-2 py-1.5 text-[12px] hover:border-border-strong"
                title={p.description}
              >
                <input type="checkbox" className="checkbox mt-0.5" checked={checked} onChange={() => togglePermission(p.key)} disabled={disabled} />
                <span className="min-w-0">
                  <span className="block text-text">{p.label}</span>
                  <span className="mono block text-[10.5px] text-text-faint">{p.key}</span>
                </span>
              </label>
            )
          })}
        </div>
        {values.permissions.filter((p) => !PERMISSION_PRESETS.some((x) => x.key === p)).length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {values.permissions
              .filter((p) => !PERMISSION_PRESETS.some((x) => x.key === p))
              .map((p) => (
                <button
                  key={p}
                  type="button"
                  className="badge badge-accent gap-1"
                  onClick={() => set('permissions', values.permissions.filter((x) => x !== p))}
                  title="点击移除"
                  disabled={disabled}
                >
                  <span className="mono">{p}</span> ✕
                </button>
              ))}
          </div>
        )}
        <div className="mt-1.5 flex gap-1.5">
          <input
            className="input mono h-7 flex-1 text-[12px]"
            value={values.customPermission}
            onChange={(e) => set('customPermission', e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                addCustom()
              }
            }}
            placeholder="自定义权限键（如 network.github）"
            aria-label="自定义权限键"
            disabled={disabled}
          />
          <button type="button" className="btn btn-sm" onClick={addCustom} disabled={disabled || !values.customPermission.trim()}>
            添加
          </button>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="source-pinned">
            版本锁定（pinned_version）
          </label>
          <input id="source-pinned" className="input mono mt-1 h-8 text-[12px]" value={values.pinned_version} onChange={(e) => set('pinned_version', e.target.value)} placeholder="留空表示不锁定版本" disabled={disabled} />
        </div>
        <label className="flex items-end gap-2 pb-1.5 text-[12px] text-text">
          <input type="checkbox" className="checkbox" checked={values.locked} onChange={(e) => set('locked', e.target.checked)} disabled={disabled} />
          登记后立即锁定，禁止任何更新
        </label>
      </div>

      <div>
        <label className="label" htmlFor="source-note">
          备注
        </label>
        <textarea id="source-note" className="textarea mt-1 min-h-[52px] text-[12px]" value={values.note} onChange={(e) => set('note', e.target.value)} placeholder="来源说明、审核依据或风险备注" disabled={disabled} />
      </div>

      <p className="rounded-[6px] border border-border bg-bg-elev2 px-2.5 py-2 text-[11.5px] leading-relaxed text-text-muted">
        登记后等待审核。远程 ZIP 安装时校验 SHA-256，有签名时还需本机信任公钥。初始签名状态为
        <span className="mono"> unknown </span>
        并在界面显示为「未核验」，扫描状态为
        <span className="mono"> not_run</span>
        。登记来源会写入安全审计日志（<span className="mono">source.create</span>）。
      </p>
    </div>
  )
}
