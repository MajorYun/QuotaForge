import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export function MarkdownView({ content }: { content: string }) {
  return (
    <div className="qf-prose max-w-[780px]">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, href }) => (
            <a href={href} target="_blank" rel="noreferrer noopener">
              {children}
            </a>
          ),
          img: ({ alt, src }) => (
            <span className="inline-code text-[11.5px] text-text-muted">
              [图片{alt ? `: ${alt}` : ''}{src ? ` · ${String(src).slice(0, 80)}` : ''}]
            </span>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}
