import type { Language } from '@/lib/api/types'

/**
 * Three example conversations, each fixed to one language.
 *
 * These are *not* the same thing as `JOURNEYS`. A journey adapts to whatever
 * language the interface is in; an example is a demonstration of one language,
 * so its question is written once, in that language, and switching the
 * interface does not rewrite it. Clicking one switches the interface to match,
 * because an answer arriving in Hindi under English chrome reads as a bug.
 *
 * ## Nothing here is an answer
 *
 * Each entry carries a question and a follow-up and nothing else. Both are
 * submitted through the ordinary send path, so what comes back is whatever
 * the backend genuinely returns against the indexed corpus -- including an
 * abstention. There is no stored response, no expected answer, and no
 * citation written down here. An example that shipped its own answer would be
 * a fabricated one by definition, since the corpus it is answering from can
 * change between now and the click.
 *
 * The follow-ups are deliberately chosen to be *checkable* rather than
 * flattering. "क्या इन चार्जेस के अलावा कोई न्यूनतम बैलेंस भी रखना पड़ता है?" asks about
 * minimum balance, which is a different thing from a service charge; if the
 * indexed schedule of charges does not establish it, the honest outcome is
 * the assistant saying so in Hindi, and that is a successful demonstration of
 * the product rather than a failed one.
 */
export interface ExampleConversation {
  id: 'savings-hi' | 'debit-card-en' | 'fd-hi-latn'
  /** The language the example is asked and answered in. */
  language: Language
  /** How the language is named to the reader, in that language. */
  languageLabel: string
  /** Submitted verbatim. */
  question: string
  /** Offered after the first answer arrives. Submitted verbatim. */
  followUp: string
  /** One line of context, in the example's own language. */
  hint: string
  /**
   * Shown larger and first. Exactly one example is primary -- the Hindi one,
   * because multilingual retrieval is the capability least likely to be
   * believed without being seen.
   */
  primary: boolean
}

export const EXAMPLE_CONVERSATIONS: readonly ExampleConversation[] = [
  {
    id: 'savings-hi',
    language: 'hi',
    languageLabel: 'हिंदी',
    question: 'बचत खाते पर कौन-कौन से सर्विस चार्ज लगते हैं?',
    followUp: 'क्या इन चार्जेस के अलावा कोई न्यूनतम बैलेंस भी रखना पड़ता है?',
    hint: 'बचत खाते की शुल्क अनुसूची से उत्तर, स्रोत सहित',
    primary: true,
  },
  {
    id: 'debit-card-en',
    language: 'en',
    languageLabel: 'English',
    question: 'What are the charges for a debit card?',
    followUp: 'Do these charges apply every year?',
    hint: 'Answered from the indexed schedule of charges, with sources',
    primary: false,
  },
  {
    id: 'fd-hi-latn',
    language: 'hi-latn',
    languageLabel: 'Hinglish',
    question: 'FD par interest kaise calculate aur pay hota hai?',
    followUp: 'Kya premature withdrawal par penalty lagti hai?',
    hint: 'Fixed deposit documents se jawab, source ke saath',
    primary: false,
  },
]

/**
 * The follow-up to offer after an example's first answer, or null.
 *
 * Matched on the question that was actually asked, so it appears after the
 * example's own answer and nowhere else. It is offered whatever that answer
 * said -- including an abstention, where "is there also a minimum balance?"
 * is exactly the question a reader is left with.
 */
export function followUpAfter(question: string | null | undefined): ExampleConversation | null {
  if (!question) return null
  return exampleFor(question)
}

/** The example whose question matches `text`, if any. */
export function exampleFor(text: string): ExampleConversation | null {
  const needle = text.trim()
  return EXAMPLE_CONVERSATIONS.find((example) => example.question === needle) ?? null
}
