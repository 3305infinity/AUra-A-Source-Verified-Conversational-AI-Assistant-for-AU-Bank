import { describe, expect, it } from 'vitest'

import { EXAMPLE_CONVERSATIONS, exampleFor, followUpAfter } from './examples'

/**
 * These examples are hard-coded questions, which the welcome screen
 * deliberately moved away from once before: a hand-authored chip list ended up
 * offering five questions the corpus could not answer. The protection this
 * time is not that the questions are verified in advance -- they cannot be,
 * since the corpus changes -- but that nothing here carries an answer. These
 * tests pin that: an example is a question and a follow-up, and no field
 * exists for a response, a citation or an expected figure.
 */
describe('example conversations', () => {
  it('offers one of each language, with Hindi primary', () => {
    expect(EXAMPLE_CONVERSATIONS.map((example) => example.language)).toEqual([
      'hi',
      'en',
      'hi-latn',
    ])
    const primary = EXAMPLE_CONVERSATIONS.filter((example) => example.primary)
    expect(primary).toHaveLength(1)
    expect(primary[0]!.language).toBe('hi')
  })

  it('names each language in that language', () => {
    expect(EXAMPLE_CONVERSATIONS.map((example) => example.languageLabel)).toEqual([
      'हिंदी',
      'English',
      'Hinglish',
    ])
  })

  it('carries a question and a follow-up and no answer', () => {
    for (const example of EXAMPLE_CONVERSATIONS) {
      expect(example.question.trim()).not.toBe('')
      expect(example.followUp.trim()).not.toBe('')
      // The guarantee that matters: there is nowhere here to put a fabricated
      // answer, figure or citation, so none can be shipped by accident.
      expect(Object.keys(example).sort()).toEqual([
        'followUp',
        'hint',
        'id',
        'language',
        'languageLabel',
        'primary',
        'question',
      ])
    }
  })

  it('asks each question in the script of its own language', () => {
    const [hindi, english, hinglish] = EXAMPLE_CONVERSATIONS
    expect(hindi!.question).toMatch(/[ऀ-ॿ]/)
    expect(hindi!.followUp).toMatch(/[ऀ-ॿ]/)
    // Hinglish is Hindi written in Latin script, so it must *not* be Devanagari.
    expect(hinglish!.question).not.toMatch(/[ऀ-ॿ]/)
    expect(english!.question).not.toMatch(/[ऀ-ॿ]/)
  })

  it('never says "demo" anywhere a customer can read it', () => {
    const visible = EXAMPLE_CONVERSATIONS.flatMap((example) => [
      example.question,
      example.followUp,
      example.hint,
      example.languageLabel,
    ])
    for (const text of visible) expect(text.toLowerCase()).not.toContain('demo')
  })
})

describe('followUpAfter', () => {
  it('offers the follow-up belonging to the question that was asked', () => {
    const hindi = EXAMPLE_CONVERSATIONS[0]!
    expect(followUpAfter(hindi.question)?.followUp).toBe(hindi.followUp)
    expect(followUpAfter(hindi.question)?.language).toBe('hi')
  })

  it('ignores surrounding whitespace', () => {
    const hindi = EXAMPLE_CONVERSATIONS[0]!
    expect(followUpAfter(`  ${hindi.question}  `)?.followUp).toBe(hindi.followUp)
  })

  it('offers nothing after a question that is not an example', () => {
    expect(followUpAfter('What is the IFSC code?')).toBeNull()
    expect(followUpAfter(null)).toBeNull()
    expect(followUpAfter(undefined)).toBeNull()
    expect(followUpAfter('')).toBeNull()
  })

  it('does not chain: a follow-up has no follow-up of its own', () => {
    // Otherwise the pair would loop, and two turns is what was asked for.
    for (const example of EXAMPLE_CONVERSATIONS) {
      expect(exampleFor(example.followUp)).toBeNull()
    }
  })
})
