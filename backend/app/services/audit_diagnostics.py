"""Safe, fixed audit diagnostics. Never copy a provider exception into CEO evidence."""
from ..providers.base import ProviderError

MESSAGES = {
    "provider_error":"审查提供方执行失败；请查看本机提供方状态",
    "audit_provider_failure":"审查提供方或本地处理异常；未采纳输出",
    "audit_local_permission":"审查期间发生文件或权限访问错误；未采纳输出",
    "audit_interrupted":"应用关闭或重启，中断了审查；原始交付已保留",
    "audit_authority_changed":"审查期间授权或角色、账号、配额约束发生变化；未采纳输出",
    "audit_cleanup_failed":"临时审查目录清理失败；未采纳输出",
    "audit_stream_error":"审查事件流格式或状态异常；未采纳输出",
    "audit_stream_closed":"审查事件流在确认成功前关闭；未采纳输出",
    "audit_protocol_error":"审查最终报告协议不合法；未采纳输出",
    "audit_unparsable":"最终审查报告不是约定的单一 JSON 对象",
    "review_invalid":"审查报告与独立审查证据不匹配",
    "review_not_independent":"审查角色或会话未能保持独立",
    "audit_rework":"审查要求修改交付物",
    "audit_blocked":"审查发现阻断问题",
    "delivery_final_missing":"缺少独立的最终交付事件",
    "delivery_multiple_finals":"收到多个最终交付事件",
    "delivery_protocol_markup":"最终交付混入模型控制标记",
    "delivery_tool_forbidden":"受限审查尝试调用未授权工具",
    "delivery_invalid_json":"最终交付不是单一 JSON 对象",
    "delivery_invalid_content":"最终交付内容格式无效",
    "delivery_encoding":"最终交付字符编码无效",
    "delivery_size":"最终交付超出大小限制",
    "codex_terminal_missing":"Codex 未确认回合成功结束",
    "codex_terminal_invalid":"Codex 回合结束状态或标识不合法",
    "codex_final_missing":"Codex 成功回合缺少独立最终消息",
    "codex_final_ambiguous":"Codex 成功回合存在多个无法区分的最终消息",
    "timeout":"审查超过时限",
    "quota_exceeded":"审查账号额度不足",
    "rate_limited":"审查账号触发请求频率限制",
    "auth_expired":"审查账号需要重新授权",
    "unavailable":"审查提供方不可用",
    "capability_unavailable":"提供方缺少审查能力",
    "guard_triggered":"审查被运行守卫中止",
    "audit_cancelled":"重审已取消",
}


def public_error(code):
    code = code if isinstance(code,str) and code in MESSAGES else "audit_provider_failure"
    return {"code":code,"message":MESSAGES[code]}


def from_exception(exc):
    if isinstance(exc,ProviderError):
        return public_error(exc.code)
    if isinstance(exc,PermissionError):
        return public_error("audit_local_permission")
    if isinstance(exc,(ConnectionError,EOFError)):
        return public_error("audit_stream_closed")
    if isinstance(exc,(ValueError,TypeError,KeyError)):
        return public_error("audit_stream_error")
    return public_error("audit_provider_failure")
