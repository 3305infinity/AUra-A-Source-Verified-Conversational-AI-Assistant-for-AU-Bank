import { describe, expect, it } from 'vitest'

import { makeAnswer, makeAssistantResponse, makeConflict } from '@/test/factories'

import { followUpsFor } from './followUps'

describe('followUpsFor', () => {
  it('offers nothing when the response carries nothing to ask about', () => {
    // The important case. With no aspects, conflicts or products there is no
    // honest follow-up available, and the correct output is an empty list —
    // not a generic banking question that implies content exists.
    expect(
      followUpsFor(
        makeAssistantResponse({
          answer: makeAnswer({ claims: [], unanswered_aspects: [], conflicts: [] }),
          products: [],
        }),
      ),
    ).toEqual([])
  })

  it('offers nothing for a null response', () => {
    expect(followUpsFor(null)).toEqual([])
  })

  it('asks about aspects the backend said it did not cover', () => {
    const followUps = followUpsFor(
      makeAssistantResponse({
        answer: makeAnswer({ unanswered_aspects: ['international usage'] }),
        products: [],
      }),
    )

    expect(followUps.map((followUp) => followUp.question)).toEqual([
      'What about international usage?',
    ])
  })

  it('asks why sources disagree when the backend reported a conflict', () => {
    const followUps = followUpsFor(
      makeAssistantResponse({
        answer: makeAnswer({
          unanswered_aspects: [],
          conflicts: [makeConflict({ subject: 'the annual fee' })],
        }),
        products: [],
      }),
    )

    expect(followUps[0]?.question).toBe('Why do the sources differ on the annual fee?')
  })

  it('names only products the response itself returned', () => {
    const followUps = followUpsFor(
      makeAssistantResponse({
        answer: makeAnswer({ unanswered_aspects: [], conflicts: [] }),
        products: ['Everyday Saver'],
      }),
    )

    expect(followUps.map((followUp) => followUp.question)).toEqual([
      'Tell me about Everyday Saver.',
    ])
  })

  it('caps the list at three and does not repeat a question', () => {
    const followUps = followUpsFor(
      makeAssistantResponse({
        answer: makeAnswer({ unanswered_aspects: ['a', 'b', 'c', 'd'], conflicts: [] }),
        products: ['a'],
      }),
    )

    expect(followUps).toHaveLength(3)
    expect(new Set(followUps.map((followUp) => followUp.question)).size).toBe(3)
  })
})
