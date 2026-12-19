/**
 * Corpus readiness for the welcome screen.
 *
 * Lives here rather than in `ChatView` because `ChatView` is shared with the
 * embeddable widget and deliberately owns no state. `WelcomeScreen` is a
 * leaf, so it can fetch for itself and both shells get the behaviour without
 * either having to thread a prop through.
 *
 * Note what this hook does *not* do on failure: it does not fall back to a
 * default list of questions. If the status call fails we do not know what the
 * corpus contains, and inventing six plausible banking questions is exactly
 * the behaviour being removed. `status` stays null and the screen offers
 * nothing.
 */
import { useEffect, useRef, useState } from 'react'

import { getCorpusStatus, type CorpusStatus } from '@/lib/api/corpus'

export type CorpusLoadState = 'loading' | 'ready' | 'error'

export interface CorpusStatusState {
  status: CorpusStatus | null
  loadState: CorpusLoadState
}

export function useCorpusStatus(): CorpusStatusState {
  const [status, setStatus] = useState<CorpusStatus | null>(null)
  const [loadState, setLoadState] = useState<CorpusLoadState>('loading')

  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    const controller = new AbortController()

    getCorpusStatus({ signal: controller.signal })
      .then((result) => {
        if (!mounted.current) return
        setStatus(result)
        setLoadState('ready')
      })
      .catch(() => {
        if (!mounted.current) return
        // The message is not surfaced. A user opening a chat cannot act on
        // "corpus.state: expected a string", and the welcome screen is not an
        // operator surface — the admin dashboard is. Here it only decides
        // whether chips can honestly be shown.
        setLoadState('error')
      })

    return () => {
      mounted.current = false
      controller.abort()
    }
  }, [])

  return { status, loadState }
}
