import { describe, expect, it } from 'vitest'

import { makeAssistantResponse, makeEmiResponse } from '@/test/factories'
import type { AssistantResponse, CalculationInputs } from '@/lib/api/assistantTypes'

import { suppliedInputsFor } from './calculationFollowUp'
import type { AssistantMessage, ChatMessage } from './types'

const SUPPLIED: CalculationInputs = {
  principal: '5000000',
  annual_rate_percent: '10.5',
  tenure_months: 60,
  compounding: null,
  inferred_fields: [],
}

const NOTHING_SUPPLIED: CalculationInputs = {
  principal: null,
  annual_rate_percent: null,
  tenure_months: null,
  compounding: null,
  inferred_fields: [],
}

function user(id: string, text: string): ChatMessage {
  return { id, role: 'user', text, at: 0 }
}

function assistant(id: string, response: AssistantResponse | null): AssistantMessage {
  return {
    id,
    role: 'assistant',
    at: 0,
    status: 'complete',
    response,
    text: response?.message ?? '',
    error: null,
    requestedLanguage: 'en',
    question: '',
    calculation: null,
    clientMessageId: null,
    evidenceStatus: 'not_applicable',
    withheldClaims: 0,
  }
}

/** The four-message thread the stored transcript actually holds. */
function emiThread(inputs: CalculationInputs = SUPPLIED): ChatMessage[] {
  const prompt: AssistantResponse = {
    ...makeEmiResponse(),
    status: 'needs_input',
    emi: null,
    calculation_inputs: NOTHING_SUPPLIED,
  }
  const result: AssistantResponse = {
    ...makeEmiResponse(),
    status: 'completed',
    calculation_inputs: inputs,
  }
  return [
    user('u1', 'Calculate the EMI for a loan'),
    assistant('a1', prompt),
    user('u2', 'Calculate the EMI for a loan'),
    assistant('a2', result),
  ]
}

describe('suppliedInputsFor', () => {
  it('labels the follow-up turn with the figures it supplied', () => {
    // The second user row carries the same text as the first, so without
    // this the transcript reads as the user asking twice and the values they
    // typed appear in no user turn at all.
    expect(suppliedInputsFor(emiThread(), 2)).toEqual(SUPPLIED)
  })

  it('leaves the original question alone', () => {
    expect(suppliedInputsFor(emiThread(), 0)).toBeNull()
  })

  it('returns null for assistant turns', () => {
    expect(suppliedInputsFor(emiThread(), 1)).toBeNull()
    expect(suppliedInputsFor(emiThread(), 3)).toBeNull()
  })

  it('requires the preceding turn to be the prompt that asked', () => {
    // A question that happens to carry its own numbers is not a follow-up to
    // anything, and relabelling it would claim a prompt that never ran.
    const thread: ChatMessage[] = [
      user('u1', 'EMI on 50 lakh at 10.5% for 60 months'),
      assistant('a1', { ...makeEmiResponse(), calculation_inputs: SUPPLIED }),
    ]
    expect(suppliedInputsFor(thread, 0)).toBeNull()
  })

  it('requires the following turn to carry values', () => {
    // A second attempt that still supplied nothing has nothing to show.
    expect(suppliedInputsFor(emiThread(NOTHING_SUPPLIED), 2)).toBeNull()
  })

  it('returns null when the following answer has no calculation at all', () => {
    const thread: ChatMessage[] = [
      user('u1', 'Calculate the EMI for a loan'),
      assistant('a1', { ...makeEmiResponse(), status: 'needs_input', emi: null }),
      user('u2', 'What are the fees?'),
      assistant('a2', makeAssistantResponse()),
    ]
    expect(suppliedInputsFor(thread, 2)).toBeNull()
  })

  it('returns null at the edges of the thread', () => {
    expect(suppliedInputsFor(emiThread(), -1)).toBeNull()
    expect(suppliedInputsFor([user('u1', 'hello')], 0)).toBeNull()
  })

  it('survives an unreadable stored payload on either neighbour', () => {
    // `response` is null when a stored payload could not be parsed. Reading
    // through it must not throw and must not guess.
    const thread: ChatMessage[] = [
      user('u1', 'Calculate the EMI for a loan'),
      assistant('a1', null),
      user('u2', 'Calculate the EMI for a loan'),
      assistant('a2', null),
    ]
    expect(suppliedInputsFor(thread, 2)).toBeNull()
  })
})
