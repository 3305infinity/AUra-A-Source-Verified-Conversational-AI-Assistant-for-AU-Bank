/**
 * Display formatting.
 *
 * Every function here refuses to invent. A date that will not parse is shown
 * as the raw backend string rather than as "Invalid Date" or silently dropped,
 * and a missing value returns `null` so the caller renders an explicit
 * unavailable marker instead of an empty span.
 */

/** Human-readable citation metadata field names. */
const FIELD_LABELS: Record<string, string> = {
  source_url: 'Source link',
  document_title: 'Document title',
  effective_date: 'Effective date',
  page_number: 'Page number',
  section_title: 'Section',
  location: 'Location in document',
  retrieved_at: 'Retrieval date',
  document_version: 'Document version',
}

export function fieldLabel(field: string): string {
  return FIELD_LABELS[field] ?? field.replace(/_/g, ' ')
}

/** Format an ISO date (`YYYY-MM-DD`). Returns the input unchanged if unparseable. */
export function formatDate(value: string | null): string | null {
  if (!value) return null
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}

/** Relative time for conversation timestamps. */
export function formatRelative(timestamp: number): string {
  const seconds = Math.floor((Date.now() - timestamp) / 1000)
  if (seconds < 60) return 'Just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days}d ago`
  return new Date(timestamp).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

/**
 * The hostname of a source URL, for a compact citation chip.
 * Returns `null` for anything that is not a parseable absolute URL — a
 * relative or malformed string must not be presented as a live link.
 */
export function hostnameOf(url: string | null): string | null {
  if (!url) return null
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return null
  }
}

/** Truncate for a sidebar title without cutting mid-word where avoidable. */
export function truncate(value: string, max: number): string {
  const trimmed = value.trim()
  if (trimmed.length <= max) return trimmed
  const slice = trimmed.slice(0, max)
  const lastSpace = slice.lastIndexOf(' ')
  return `${(lastSpace > max * 0.6 ? slice.slice(0, lastSpace) : slice).trimEnd()}…`
}

/** `start_time_seconds` -> `m:ss`, for citations into transcribed media. */
export function formatTimecode(seconds: number | null): string | null {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return null
  const whole = Math.floor(seconds)
  const minutes = Math.floor(whole / 60)
  const remainder = whole % 60
  return `${minutes}:${String(remainder).padStart(2, '0')}`
}
