import type { Language } from '@/lib/api/types'

/**
 * A guided journey: one button that asks one real question.
 *
 * Every journey submits its `question` through the ordinary `onSend` path —
 * the same call the composer makes. None of them opens a special-case screen
 * or renders a canned result, so a journey can only ever show what the backend
 * genuinely returned, abstention included.
 *
 * The phrasing is chosen to match the deterministic intent router in
 * `apps/api/app/services/assistant/intent.py`, which is keyword-driven with no
 * model in the path. "Calculate" carries both a calculator term and a compute
 * term because the router deliberately requires both: "what is an EMI?" is a
 * definition question and must reach the FAQ workflow instead.
 */
export interface Journey {
  id: 'fee' | 'product' | 'calculate'
  /** Submitted verbatim. */
  question: Record<Language, string>
  label: Record<Language, string>
  hint: Record<Language, string>
  /**
   * Whether the journey can only succeed against indexed documents.
   *
   * The calculator cannot: it is deterministic arithmetic over values the user
   * supplies, so it works with an empty corpus. The other two retrieve, and
   * with nothing approved to read they will abstain — which the welcome screen
   * says in advance rather than letting the reader discover it as a failure.
   */
  needsCorpus: boolean
}

export const JOURNEYS: readonly Journey[] = [
  {
    id: 'fee',
    question: {
      en: 'What are the fees and charges?',
      hi: 'शुल्क और प्रभार क्या हैं?',
      'hi-latn': 'Fees aur charges kya hain?',
    },
    label: { en: 'Find a fee', hi: 'शुल्क ढूँढें', 'hi-latn': 'Fee dhoondhein' },
    hint: {
      en: 'Searches indexed documents for charges',
      hi: 'अनुक्रमित दस्तावेज़ों में प्रभार खोजता है',
      'hi-latn': 'Indexed documents mein charges dhoondhta hai',
    },
    needsCorpus: true,
  },
  {
    id: 'product',
    question: {
      en: 'What savings accounts do you offer?',
      hi: 'आप कौन-कौन से बचत खाते प्रदान करते हैं?',
      'hi-latn': 'Aap kaun se savings accounts offer karte hain?',
    },
    label: {
      en: 'Find the right product',
      hi: 'सही उत्पाद चुनें',
      'hi-latn': 'Sahi product chunein',
    },
    hint: {
      en: 'Lists products named in indexed documents',
      hi: 'अनुक्रमित दस्तावेज़ों में नामित उत्पाद दिखाता है',
      'hi-latn': 'Indexed documents mein diye gaye products dikhata hai',
    },
    needsCorpus: true,
  },
  {
    id: 'calculate',
    question: {
      en: 'Calculate the EMI for a loan',
      hi: 'ऋण के लिए ईएमआई की गणना करें',
      'hi-latn': 'Loan ke liye EMI calculate karein',
    },
    label: { en: 'Calculate', hi: 'गणना करें', 'hi-latn': 'Calculate karein' },
    hint: {
      en: 'Works without indexed content — you supply the figures',
      hi: 'अनुक्रमित सामग्री के बिना भी काम करता है — आँकड़े आप देते हैं',
      'hi-latn': 'Indexed content ke bina bhi chalta hai — figures aap dete hain',
    },
    needsCorpus: false,
  },
]
