import { ShieldAlert } from 'lucide-react'

import { Markdown } from '@/components/ui/Markdown'
import type { AnswerResponse, Language } from '@/lib/api/types'

import { AnswerStateBadge } from './AnswerStateBadge'
import { ClaimList } from './ClaimList'
import { ConflictPanel } from './ConflictPanel'
import { LanguageMismatchNotice } from './LanguageMismatchNotice'
import { LimitationsNote } from './LimitationsNote'
import { RetrievalAssessment } from './RetrievalAssessment'
import { SafeHandoff } from './SafeHandoff'
import { UnansweredAspects } from './UnansweredAspects'
import { presentationFor } from './answerState'
import { labelContradictsScript } from './answerScript'

/**
 * A complete grounded answer.
 *
 * ## The one rule this component enforces
 *
 * **Verified information and unavailable information never look the same.**
 *
 * When `state` is grounded (`answered` / `partial`), the claim list is the
 * primary content: each statement carries its own citations and the free text
 * is demoted to a summary. When it is not grounded, there are no claims to
 * show, so the state explanation becomes the content and the free text is
 * rendered as the backend's own explanation of its refusal.
 *
 * `answer.text` is deliberately *not* the headline in the grounded case. It is
 * a concatenation of claim sentences, and showing it prominently invites
 * reading past the citations attached to each one.
 *
 * `rejected_claim_count` is surfaced whenever it is non-zero: it means the
 * provider proposed statements the evidence did not support and verification
 * threw them away. That is the grounding layer working, and it is worth
 * showing — a silently shortened answer looks like a thin one.
 */
export function AnswerCard({
  response,
  requestedLanguage,
  showStatus = true,
}: {
  response: AnswerResponse
  /** What the user selected, to detect a mismatch with what came back. */
  requestedLanguage: Language
  /**
   * Set false when an enclosing card already states the same status.
   * `AssistantCard` does this when the workflow status and the answer state
   * carry the identical label — two badges reading "Not enough evidence" one
   * above the other is noise, not emphasis. It is never false when the two
   * differ, because then both are telling the reader something.
   */
  showStatus?: boolean
}) {
  const { answer, retrieval_assessment: assessment } = response
  const presentation = presentationFor(answer.state)
  const hasClaims = answer.claims.length > 0

  // The backend reports the language the answer was *composed for*, not the
  // script its text is in. The extractive provider quotes English documents
  // verbatim for a Hindi question and still reports `hi`, so the mismatch
  // notice below -- which compares requested against received -- stays silent
  // on exactly the case a reader most needs told about.
  const quotesContradictLabel = labelContradictsScript(answer.language, [
    answer.text,
    ...answer.claims.map((claim) => claim.text),
  ])

  return (
    <div className="space-y-3">
      {/* --- status ------------------------------------------------------- */}
      {showStatus && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <AnswerStateBadge state={answer.state} />
          <span className="text-xs text-ink-subtle">{presentation.description}</span>
        </div>
      )}

      {/* --- out of scope: a refusal, not an answer ------------------------ */}
      {answer.state === 'out_of_scope' ? (
        <SafeHandoff message={answer.text} />
      ) : (
        <>
          {/* --- grounded content ----------------------------------------
              Comparisons are no longer pivoted out of claim `aspect` values
              here: the assistant endpoint returns a structured `comparison`
              table, which `ComparisonMatrix` renders alongside this card. */}
          {hasClaims ? (
            <ClaimList claims={answer.claims} />
          ) : (
            answer.text && (
              <div className="rounded-lg border border-hairline bg-surface-sunken p-3.5">
                <Markdown>{answer.text}</Markdown>
              </div>
            )
          )}

          <UnansweredAspects aspects={answer.unanswered_aspects} />
          <ConflictPanel conflicts={answer.conflicts} />
        </>
      )}

      {/* --- verification transparency ------------------------------------ */}
      {answer.rejected_claim_count > 0 && (
        <div className="flex items-start gap-2 rounded-lg border border-caution/20 bg-caution-soft px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-caution" aria-hidden="true" />
          <p className="text-xs leading-5 text-caution">
            {answer.rejected_claim_count === 1
              ? '1 proposed statement was discarded'
              : `${answer.rejected_claim_count} proposed statements were discarded`}{' '}
            because the cited evidence did not support it. Only verified statements are shown
            above.
          </p>
        </div>
      )}

      <LanguageMismatchNotice
        requested={requestedLanguage}
        received={answer.language}
        quotesContradictLabel={quotesContradictLabel}
      />
      <LimitationsNote limitations={answer.limitations} language={answer.language} />
      <RetrievalAssessment assessment={assessment} />

      {/* Provider attribution. `disabled` is a real, shipped configuration in
          which no prose is composed at all, so naming it prevents the empty
          answer from looking like a failure. */}
      <p className="text-[0.6875rem] text-ink-subtle">
        Generated by the <span className="font-medium">{answer.provider}</span> provider
        {answer.model_name ? ` (${answer.model_name})` : ''}.
        {answer.provider === 'disabled' &&
          ' Answer composition is switched off in this deployment; the evidence above is returned so it can be read directly.'}
      </p>
    </div>
  )
}
