import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { cn } from '@/lib/cn'

/**
 * Markdown for answer text.
 *
 * Two deliberate restrictions:
 *
 * 1. **No raw HTML.** `rehype-raw` is not installed, so react-markdown escapes
 *    HTML by default. Answer text is assembled from retrieved document
 *    content, which the backend labels `untrusted` on every passage; rendering
 *    HTML from it would be an injection path straight through the grounding
 *    work.
 * 2. **No code blocks.** Financial answers are prose, numbers and tables.
 *    Monospace styling would make a quoted account-fee table look like a code
 *    sample, so fenced blocks render as ordinary quoted prose instead.
 */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn('aura-prose', className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          // Headings inside a chat bubble would compete with the page
          // structure; flatten them to emphasised text.
          h1: ({ children: content }) => (
            <p className="mb-2 font-semibold text-ink">{content}</p>
          ),
          h2: ({ children: content }) => (
            <p className="mb-2 font-semibold text-ink">{content}</p>
          ),
          h3: ({ children: content }) => (
            <p className="mb-2 font-semibold text-ink">{content}</p>
          ),
          a: ({ children: content, href }) => (
            <a href={href} target="_blank" rel="noopener noreferrer nofollow">
              {content}
            </a>
          ),
          code: ({ children: content }) => <span>{content}</span>,
          pre: ({ children: content }) => (
            <div className="mb-3 border-l-2 border-hairline pl-3 text-ink-muted">
              {content}
            </div>
          ),
          table: ({ children: content }) => (
            <div className="mb-3 overflow-x-auto">
              <table>{content}</table>
            </div>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}
