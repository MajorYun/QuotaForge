export function LogoMark({ size = 22, className = '' }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 512 512"
      className={className}
      role="img"
      aria-label="QuotaForge"
    >
      <defs>
        <linearGradient id="qf-logo-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#272c3c" />
          <stop offset="1" stopColor="#12141b" />
        </linearGradient>
        <linearGradient id="qf-logo-ring" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#f4f5fb" />
          <stop offset="1" stopColor="#b9bfd9" />
        </linearGradient>
        <linearGradient id="qf-logo-tail" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#aab0ff" />
          <stop offset="1" stopColor="#7278d6" />
        </linearGradient>
      </defs>
      <rect width="512" height="512" rx="110" fill="url(#qf-logo-bg)" />
      <rect x="5" y="5" width="502" height="502" rx="105" fill="none" stroke="#ffffff" strokeOpacity="0.08" strokeWidth="2" />
      <path d="M286.3 365.9 A124 124 0 1 1 365.9 286.3" fill="none" stroke="url(#qf-logo-ring)" strokeWidth="46" strokeLinecap="round" />
      <path d="M339 339 L398 398" stroke="url(#qf-logo-tail)" strokeWidth="46" strokeLinecap="round" />
      <circle cx="386" cy="128" r="13" fill="#8c93e8" />
    </svg>
  )
}

export function Brand({ collapsed = false }: { collapsed?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <LogoMark size={22} />
      {!collapsed && (
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="text-[13.5px] font-semibold tracking-[-0.01em] text-text">QuotaForge</span>
          <span className="eyebrow hidden xl:inline">LOCAL</span>
        </div>
      )}
    </div>
  )
}
