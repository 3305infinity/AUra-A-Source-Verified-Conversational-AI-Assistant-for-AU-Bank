/**
 * Corpus status: what the assistant actually knows, and what it can be asked.
 *
 * The welcome screen calls this before it offers anything. Suggestions arrive
 * already verified against the corpus — the backend puts each one through
 * hybrid retrieval and drops the ones that abstain — so the client's only job
 * is to render what it is given and to render *nothing* when the list is
 * empty. There is deliberately no fallback list here. A hard-coded chip is
 * how the previous version ended up offering five questions the corpus could
 * not answer.
 */
import { requestJson, type RequestOptions } from './client'

/** Whether the assistant has authorised knowledge to answer from. */
export type CorpusState = 'awaiting_content' | 'indexed_without_suggestions' | 'ready'

export interface Suggestion {
  /** Sent verbatim to the answer endpoint when clicked. */
  text: string
  /** Short chip label. */
  label: string
  sourceTitle: string | null
  sourceUrl: string | null
}

export interface CorpusStatus {
  state: CorpusState
  authorisedDocuments: number
  authorisedChunks: number
  /** Indexed but not demonstrable: fixtures, and uploads with no provenance. */
  provisionalDocuments: number
  provisionalChunks: number
  lastIndexedAt: string | null
  approvedDomains: string[]
  suggestions: Suggestion[]
}

type Obj = Record<string, unknown>

function asObject(value: unknown, what: string): Obj {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${what}: expected an object`)
  }
  return value as Obj
}

function str(value: unknown, what: string): string {
  if (typeof value !== 'string') throw new Error(`${what}: expected a string`)
  return value
}

function nullableStr(value: unknown, what: string): string | null {
  if (value === null || value === undefined) return null
  return str(value, what)
}

function int(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`${what}: expected a number`)
  }
  return value
}

const STATES: readonly CorpusState[] = [
  'awaiting_content',
  'indexed_without_suggestions',
  'ready',
]

function state(value: unknown, what: string): CorpusState {
  const raw = str(value, what)
  // An unknown state must not be coerced to `ready`. A newer backend that
  // adds a state the UI cannot render should degrade to the cautious end,
  // which is "we have nothing to offer", never to "everything is fine".
  if (!STATES.includes(raw as CorpusState)) {
    throw new Error(`${what}: unknown corpus state`)
  }
  return raw as CorpusState
}

function decodeSuggestion(value: unknown, what: string): Suggestion {
  const root = asObject(value, what)
  return {
    text: str(root.text, `${what}.text`),
    label: str(root.label, `${what}.label`),
    sourceTitle: nullableStr(root.source_title, `${what}.source_title`),
    sourceUrl: nullableStr(root.source_url, `${what}.source_url`),
  }
}

export function decodeCorpusStatus(body: unknown): CorpusStatus {
  const root = asObject(body, 'corpus')
  const rawSuggestions = root.suggestions
  if (!Array.isArray(rawSuggestions)) {
    throw new Error('corpus.suggestions: expected an array')
  }
  const rawDomains = root.approved_domains
  if (!Array.isArray(rawDomains)) {
    throw new Error('corpus.approved_domains: expected an array')
  }

  return {
    state: state(root.state, 'corpus.state'),
    authorisedDocuments: int(root.authorised_documents, 'corpus.authorised_documents'),
    authorisedChunks: int(root.authorised_chunks, 'corpus.authorised_chunks'),
    provisionalDocuments: int(root.provisional_documents, 'corpus.provisional_documents'),
    provisionalChunks: int(root.provisional_chunks, 'corpus.provisional_chunks'),
    lastIndexedAt: nullableStr(root.last_indexed_at, 'corpus.last_indexed_at'),
    approvedDomains: rawDomains.map((d, i) => str(d, `corpus.approved_domains[${i}]`)),
    suggestions: rawSuggestions.map((s, i) => decodeSuggestion(s, `corpus.suggestions[${i}]`)),
  }
}

/** Fetch corpus readiness and verified starter questions for the caller. */
export function getCorpusStatus(options?: RequestOptions): Promise<CorpusStatus> {
  return requestJson(
    '/v1/corpus/status',
    { method: 'GET' },
    decodeCorpusStatus,
    options,
  )
}
