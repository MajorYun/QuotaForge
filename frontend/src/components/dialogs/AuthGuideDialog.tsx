import { CopyButton } from '../CopyButton'
import { Modal } from '../ui/Modal'
import type { Provider } from '../../lib/types'

function guideFor(provider: Provider): { title: string; steps: string[]; commands: string[]; warning: string } {
  switch (provider.kind) {
    case 'codex':
      return {
        title: 'OpenAI Codex · 官方授权说明',
        steps: [
          '在本机安装 OpenAI Codex CLI，并确保 `codex` 命令在终端或配置的 CLI 路径中可用。',
          '在终端执行官方登录命令，按浏览器提示完成 ChatGPT 账号授权；若使用 API Key，可在账号中选择「API Key」并只粘贴到安全存储。',
          '回到 QuotaForge，在 Codex 平台下添加账号并选择认证方式，点击「检查连接」验证 CLI 与登录态。',
          '订阅额度由 ChatGPT 官方管理，通常不能实时读取；QuotaForge 会显示「未知 / 不支持实时查询」，不会捏造余额。',
        ],
        commands: ['codex login'],
        warning: 'QuotaForge 不会读取或保存你的 ChatGPT 密码，只复用本机官方 CLI 的登录态。',
      }
    case 'workbuddy':
      return {
        title: 'WorkBuddy / CodeBuddy · 官方登录说明',
        steps: [
          '在本机安装 WorkBuddy / CodeBuddy CLI，并确保 `codebuddy` 命令可用，或在平台配置中填写 CLI 路径。',
          '在终端启动 CLI 并按其官方提示完成账号登录（具体登录命令以官方文档为准）。',
          '回到 QuotaForge，在该平台下添加账号并选择「CLI 官方登录」，点击「检查连接」。',
          '积分余额以官方控制台为准；QuotaForge 无法实时查询时显示「未知」，你可以在账号编辑中手动维护额度上限，或在用量中心补录用量的方式记录消耗。',
        ],
        commands: ['codebuddy --version'],
        warning: 'QuotaForge 只调用本机官方 CLI，不代理登录流程，也不保存官方账号密码。',
      }
    case 'openai_compatible':
      return {
        title: 'OpenAI-compatible API · 配置说明',
        steps: [
          '在平台配置中填写兼容 Chat Completions 的 Base URL（通常以 /v1 结尾）。',
          '添加账号时选择「API Key」，把密钥粘贴到凭据输入框；它只会保存到 Windows 凭据管理器或本地加密库。',
          'API Key 创建后不会再显示。需要轮换时，在账号编辑中输入新值并保存。',
          '模型发现通常不可用，请手动添加平台实际支持的模型标识；用量按美元或你配置的单位分别记录。',
        ],
        commands: [],
        warning: '不要把 API Key 写入项目文件、任务描述或提示词中。',
      }
    default:
      return {
        title: 'Mock 模拟平台',
        steps: ['模拟平台不需要授权，也不访问任何真实服务。', '所有模型、事件、额度与用量都会标注为「模拟」，适合离线体验完整交付流程与故障路径。'],
        commands: [],
        warning: '模拟数据不能用于评估真实账号余额或真实模型费用。',
      }
  }
}

export function AuthGuideDialog({ open, onClose, provider }: { open: boolean; onClose: () => void; provider: Provider | null }) {
  if (!provider) return null
  const guide = guideFor(provider)
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={guide.title}
      description={`${provider.display_name} · 当前状态：${provider.status_detail || provider.status}`}
      className="max-w-[600px]"
      footer={
        <button type="button" className="btn btn-primary" onClick={onClose}>
          我知道了
        </button>
      }
    >
      <ol className="space-y-3">
        {guide.steps.map((step, i) => (
          <li key={i} className="flex gap-2.5 text-[12.5px] leading-relaxed text-text-muted">
            <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-[4px] border border-border bg-bg-elev2 text-[10.5px] font-semibold text-text-muted">
              {i + 1}
            </span>
            <span>{step}</span>
          </li>
        ))}
      </ol>
      {guide.commands.length > 0 && (
        <div className="mt-4">
          <div className="eyebrow mb-1.5">终端命令</div>
          {guide.commands.map((cmd) => (
            <div key={cmd} className="flex items-center justify-between gap-3 rounded-[6px] border border-border bg-bg px-3 py-2">
              <code className="mono text-[12px] text-text">$ {cmd}</code>
              <CopyButton text={cmd} label="复制" className="!h-6 !text-[11px]" />
            </div>
          ))}
        </div>
      )}
      <div className="mt-4 rounded-[6px] border border-border bg-bg-elev2 px-3 py-2.5 text-[11.5px] leading-relaxed text-text-muted">
        {guide.warning} 完成配置后，请回到本页点击「检查连接」获取真实状态。
      </div>
    </Modal>
  )
}
