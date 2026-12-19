/**
 * State for the answers-and-feedback panel.
 *
 * Separate from `useAdminCorpus` on purpose. That hook owns the crawl control
 * plane, which is about documents; this one is about answers. They fail
 * independently — analytics can load while the crawl overview 500s, and an
 * operator should still see the half that worked.
 *
 * Both calls are fired once per mount and once per explicit reload. There is
 * no polling: Request W asks for no expensive query on every dashboard
 * refresh, and these are grouped aggregates over a per-answer table.
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import { getAdminAnswerAnalytics } from '@/lib/api/analytics'
import { getAdminFeedbackSummary } from '@/lib/api/feedback'
import type { AnswerAnalytics } from '@/lib/api/analyticsTypes'
import type { FeedbackAggregate } from '@/lib/api/feedbackTypes'
import { AuraApiError } from '@/lib/api/errors'

import type { LoadState } from './useAdminCorpus'

/** Matches the backend default. Bounded; there is no "all time" option. */
export const ANALYTICS_WINDOW_DAYS = 30

function message(error: unknown): string {
  return error instanceof AuraApiError
    ? error.message
    : 'Something went wrong while talking to AUra.'
}

export interface AnswerAnalyticsState {
  analytics: AnswerAnalytics | null
  analyticsState: LoadState
  analyticsError: string | null
  feedback: FeedbackAggregate | null
  feedbackState: LoadState
  feedbackError: string | null
  windowDays: number
  reload: () => void
}

export function useAnswerAnalytics(days: number = ANALYTICS_WINDOW_DAYS): AnswerAnalyticsState {
  const [analytics, setAnalytics] = useState<AnswerAnalytics | null>(null)
  const [analyticsState, setAnalyticsState] = useState<LoadState>('idle')
  const [analyticsError, setAnalyticsError] = useState<string | null>(null)

  const [feedback, setFeedback] = useState<FeedbackAggregate | null>(null)
  const [feedbackState, setFeedbackState] = useState<LoadState>('idle')
  const [feedbackError, setFeedbackError] = useState<string | null>(null)

  // Guards a response arriving after the panel has gone. Without it an
  // unmount during a slow aggregate sets state on a dead component.
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const reload = useCallback(() => {
    setAnalyticsState('loading')
    setAnalyticsError(null)
    getAdminAnswerAnalytics(days)
      .then((result) => {
        if (!mounted.current) return
        setAnalytics(result)
        setAnalyticsState('ready')
      })
      .catch((error: unknown) => {
        if (!mounted.current) return
        // The previous figures are left on screen rather than blanked: stale
        // numbers next to a visible error are more useful than nothing, and
        // the error says they are stale.
        setAnalyticsError(message(error))
        setAnalyticsState('error')
      })

    setFeedbackState('loading')
    setFeedbackError(null)
    getAdminFeedbackSummary(days)
      .then((result) => {
        if (!mounted.current) return
        setFeedback(result)
        setFeedbackState('ready')
      })
      .catch((error: unknown) => {
        if (!mounted.current) return
        setFeedbackError(message(error))
        setFeedbackState('error')
      })
  }, [days])

  useEffect(() => {
    reload()
  }, [reload])

  return {
    analytics,
    analyticsState,
    analyticsError,
    feedback,
    feedbackState,
    feedbackError,
    windowDays: days,
    reload,
  }
}
