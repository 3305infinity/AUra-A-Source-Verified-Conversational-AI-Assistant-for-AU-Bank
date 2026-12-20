import { Markdown } from '@/components/ui/Markdown'

/**
 * A claim's text, rendered rather than printed raw.
 *
 * ## The problem
 *
 * Claims are quoted out of stored chunks, and uploaded or crawled Markdown
 * keeps its syntax in the chunk. So a claim could arrive as
 * `**Important:** the fee is 199` or as a single table row, and the previous
 * `{claim.text}` printed the asterisks and pipes verbatim. The answer looked
 * like a rendering bug, which undermines the one thing the claim list is
 * for — showing that a figure came from a document.
 *
 * ## What this does *not* do
 *
 * It does not edit the claim. The backend's `verbatim` flag describes the
 * stored string, and rewriting that string here would quietly make the flag
 * describe something else. Everything below is presentation of the same
 * characters:
 *
 *   - Ordinary text goes through the existing `Markdown` component, which is
 *     already used for answer prose and already refuses raw HTML — retrieved
 *     content is untrusted on every path, so no second renderer with
 *     different rules is introduced here.
 *   - A lone Markdown table row is rendered as its cells. A single row is not
 *     valid GFM (a table needs a delimiter line), so a Markdown renderer
 *     would print the pipes; splitting on them is what "render this table
 *     row" means. Cell text is passed through untouched, nothing is
 *     reordered, and nothing is dropped.
 *
 * The exact stored text stays reachable: it is set as the element's `title`,
 * so a reader comparing against the source document can still see precisely
 * what was quoted.
 */

/** A row like `| Annual maintenance | 123 sample-rupees |`. */
function tableCells(text: string): string[] | null {
  const trimmed = text.trim()
  if (!trimmed.startsWith('|') || !trimmed.includes('|', 1)) return null

  // Only a *lone* row. A claim spanning several lines can be a whole table,
  // delimiter row and all, which is valid GFM and renders properly below.
  // Splitting that on pipes would flatten its rows and columns into one list.
  if (/[\r\n]/.test(trimmed)) return null

  // A delimiter row (`|---|---|`) carries no content. The backend already
  // drops these from claim candidates; handled here too so this component is
  // correct on its own rather than only in company.
  if (/^\|?[\s:|-]+$/.test(trimmed)) return null

  const cells = trimmed
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    // Not a full GFM escape implementation: `\|` is the only escape that
    // changes cell boundaries, and splitting on an escaped pipe would cut a
    // cell in half.
    .split(/(?<!\\)\|/)
    .map((cell) => cell.replace(/\\\|/g, '|').trim())
    .filter((cell) => cell !== '')

  return cells.length >= 2 ? cells : null
}

export function ClaimText({ text }: { text: string }) {
  const cells = tableCells(text)

  if (cells) {
    return (
      <span className="inline-flex flex-wrap items-baseline gap-x-2 gap-y-1" title={text}>
        {cells.map((cell, index) => (
          <span key={`${index}-${cell}`} className="inline-flex items-baseline gap-2">
            {index > 0 && (
              <span className="text-ink-subtle" aria-hidden="true">
                &middot;
              </span>
            )}
            <span
              className={
                index === 0
                  ? 'text-[0.9375rem] leading-7 text-ink'
                  : 'text-[0.9375rem] font-medium leading-7 tabular-nums text-ink'
              }
            >
              {cell}
            </span>
          </span>
        ))}
      </span>
    )
  }

  return (
    <span title={text}>
      <Markdown className="aura-claim">{text}</Markdown>
    </span>
  )
}
