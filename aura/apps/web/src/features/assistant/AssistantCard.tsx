import { AlertTriangle, CheckCircle2, HelpCircle, Route, Scale } from 'lucide-react'

import { Markdown } from '@/components/ui/Markdown'
import { AnswerCard } from '@/features/answer/AnswerCard'
import { SafeHandoff } from '@/features/answer/SafeHandoff'
import {
  presentationFor as answerPresentation,
  TONE_CLASSES,
  type AnswerTone,
} from '@/features/answer/answerState'
import { cn } from '@/lib/cn'
import type { AssistantResponse, CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { Language } from '@/lib/api/types'

import { CalculationInputForm } from './CalculationInputForm'
import { CalculationResult } from './CalculationResult'
import { ComparisonMatrix } from './ComparisonMatrix'
import { FollowUpContext } from './FollowUpContext'
import { OfficialLinks } from './OfficialLinks'
import { intentLabel, statusPresentation } from './assistantStatus'

const ICONS: Record<AnswerTone, typeof CheckCircle2> = {
  verified: CheckCircle2,
  caution: AlertTriangle,
  conflict: Scale,
  unavailable: HelpCircle,
}

/**
 * One assistant turn: whichever workflow ran, plus why it ran.
 *
 * ## Composition, not duplication
 *
 * When the backend returns a grounded `answer`, this delegates to
 * `AnswerCard` rather than re-rendering claims and citations. All the
 * grounding rules — claim-level citations, missing metadata, conflicts,
 * discarded claims, limitations — are enforced in exactly one place, and an
 * EMI answer gets the same citation treatment as a FAQ answer.
 *
 * ## Why the routing decision is visible
 *
 * `route_reason` names the deterministic rule that chose the workflow. A user
 * who asked about a fee and received a calculator can see *why*, which is the
 * difference between a fixable misunderstanding and an assistant that seems
 * to ignore the question. The backend guarantees the reason names the rule and
 * never quotes the question back.
 *
 * `notes` are always rendered. They carry the assumptions behind a figure —
 * most importantly that a supplied interest rate is **not** an AU Bank rate —
 * and a calculation shown without them invites exactly the wrong conclusion.
 */
export function AssistantCard({
  response,
  requestedLanguage,
  onSubmitCalculation,
  isSending = false,
}: {
  response: AssistantResponse
  requestedLanguage: Language
  /** Resends the question with the supplied calculation inputs. */
  onSubmitCalculation: (calculation: CalculationInputsWrite) => void
  isSending?: boolean
}) {
  const presentation = statusPresentation(response.status)
  const tone = TONE_CLASSES[presentation.tone]
  const Icon = ICONS[presentation.tone]

  // `AnswerCard` renders `answer.limitations` itself; anything already shown
  // there must not be repeated below as an assumption.
  const shown = new Set(response.answer?.limitations ?? [])
  const unseenNotes = response.notes.filter((note) => !shown.has(note))

  const isHandoff = response.status === 'handoff' || response.intent === 'account_handoff'
  const needsInput = response.status === 'needs_input'
  const isCalculation =
    response.intent === 'emi_calculation' || response.intent === 'fd_calculation'

  // Compared rather than keyed off `answer !== null`, so a workflow that one
  // day returns genuine extra context alongside an answer still shows it.
  const messageRestatesAnswer =
    response.answer !== null &&
    response.message.trim() === response.answer.text.trim()
  const showMessage = response.message !== '' && !messageRestatesAnswer

  // The workflow status and the answer state overlap but are not the same
  // field, and they can legitimately differ (`completed` + `partial`). Compare
  // the rendered labels rather than the raw values, so only an actual visual
  // duplicate is suppressed.
  // "General question — general banking question" is the label explaining
  // itself. When every word of the label already appears in the reason, the
  // reason is a restatement and is not worth a line on every answer.
  const words = (text: string) =>
    new Set(text.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean))
  const routeReasonAddsSomething = (() => {
    const reason = response.route_reason
    if (!reason) return false
    const inReason = words(reason)
    return [...words(intentLabel(response.intent))].some((word) => !inReason.has(word))
  })()

  const statusDuplicatesAnswerState =
    response.answer !== null &&
    answerPresentation(response.answer.state).label === presentation.label

  return (
    <div className="space-y-3">
      {/* --- status + workflow -------------------------------------------- */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span
          className={cn(
            'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset',
            tone.badge,
          )}
        >
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
          {presentation.label}
        </span>
        <span className="inline-flex items-center gap-1 text-[0.6875rem] text-ink-subtle">
          <Route className="h-3 w-3" aria-hidden="true" />
          {intentLabel(response.intent)}
          {/* The router's reason is often a restatement of the label it
              produced -- "General question - general banking question" -- and
              a reason that only repeats the thing it is explaining is noise
              on every single answer. Shown only when it adds a word. */}
          {routeReasonAddsSomething && ` — ${response.route_reason}`}
        </span>
      </div>

      {/* --- what a pronoun was taken to mean -----------------------------
          Above the answer, deliberately. A reader who sees the assumption
          only after reading the answer has already believed it. */}
      <FollowUpContext response={response} />

      {/* --- the workflow's own message -----------------------------------
          For an evidence-backed workflow the backend sets `message` to the
          same string as `answer.text`, which is itself the claim sentences
          concatenated. Rendering both would print the answer twice and — worse
          — show the uncited concatenation above the cited claims, which is
          exactly the reading order `AnswerCard` exists to prevent. So when the
          message only restates the answer, the answer card owns it. */}
      {isHandoff ? (
        <SafeHandoff message={response.message} />
      ) : (
        showMessage && <Markdown>{response.message}</Markdown>
        /* Rendered, not printed. For an evidence-backed workflow this string
           is built from stored chunk text, and crawled or uploaded Markdown
           keeps its syntax in the chunk -- so a plain `<p>` put `## Schedule
           of Charges` on screen with its hashes. `Markdown` is the same
           component the answer card uses, and it already refuses raw HTML,
           which retrieved content requires on every path. */
      )}

      {/* --- structured results ------------------------------------------- */}
      <CalculationResult
        emi={response.emi}
        fd={response.fd}
        inputs={response.calculation_inputs}
      />

      {needsInput && isCalculation && (
        <CalculationInputForm
          intent={response.intent}
          inputs={response.calculation_inputs}
          disabled={isSending}
          onSubmit={onSubmitCalculation}
        />
      )}

      <ComparisonMatrix rows={response.comparison} />

      {response.products.length > 0 && response.comparison.length === 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {response.products.map((product) => (
            <li
              key={product}
              className="rounded-full border border-hairline bg-white px-2.5 py-1 text-xs text-ink"
            >
              {product}
            </li>
          ))}
        </ul>
      )}

      <OfficialLinks urls={response.official_urls} />

      {/* --- the grounded answer, rendered by the one component that owns
            citation rules ------------------------------------------------- */}
      {response.answer && (
        <AnswerCard
          response={{
            question: response.question,
            answer: response.answer,
            // `include_assessment` is off by default; when the backend omits
            // the assessment, show a neutral placeholder rather than inventing
            // scores. `should_abstain: true` keeps the cautious reading.
            retrieval_assessment: response.retrieval_assessment ?? {
              strength: 'none',
              should_abstain: true,
              reason: 'none',
              explanation: 'Retrieval diagnostics were not requested for this question.',
              result_count: 0,
              strong_count: 0,
              best_dense_score: null,
              best_rrf_score: null,
              citation_gaps: [],
              thresholds_calibrated: false,
            },
            evidence: null,
          }}
          requestedLanguage={requestedLanguage}
          showStatus={!statusDuplicatesAnswerState}
        />
      )}

      {/* --- assumptions and caveats --------------------------------------
          Only notes the answer card has not already printed. For an
          evidence-backed workflow the backend copies `answer.limitations`
          into `notes`, so rendering both put the identical two sentences on
          screen twice — which reads as two separate warnings rather than one.
          The de-duplication is here rather than in the API because `notes` is
          the complete list for any other consumer, and a calculator result
          has no answer card to have shown them. */}
      {unseenNotes.length > 0 && (
        <div className="rounded-lg border border-hairline bg-surface-sunken px-3 py-2.5">
          <p className="text-xs font-medium text-ink-muted">Assumptions and limits</p>
          <ul className="mt-1 space-y-1">
            {unseenNotes.map((note) => (
              <li key={note} className="flex items-start gap-1.5 text-xs leading-5 text-ink-muted">
                <span
                  className="mt-2 h-1 w-1 shrink-0 rounded-full bg-ink-subtle"
                  aria-hidden="true"
                />
                {note}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
