/**
 * Suggested prompts and sidebar topics.
 *
 * These are *questions*, not answers. Nothing here asserts a rate, a fee or a
 * product name as fact — every one of them is sent to `POST /api/v1/answers`
 * like any typed question, and whatever comes back (including "not enough
 * evidence") is what the user sees. That distinction is what keeps the
 * suggestions from becoming a hard-coded product catalogue.
 */
import {
  Calculator,
  FileText,
  Landmark,
  PiggyBank,
  Receipt,
  Scale,
  type LucideIcon,
} from 'lucide-react'

export interface SuggestedPrompt {
  /** The question sent verbatim to the backend. */
  text: string
  /** Short label for a chip. */
  label: string
  icon: LucideIcon
}

export const SUGGESTED_PROMPTS: readonly SuggestedPrompt[] = [
  {
    label: 'Savings accounts',
    text: 'What are the different savings accounts?',
    icon: PiggyBank,
  },
  {
    label: 'Compare options',
    text: 'Compare savings account options.',
    icon: Scale,
  },
  {
    label: 'Loan documents',
    text: 'What documents are required for a personal loan?',
    icon: FileText,
  },
  {
    label: 'Calculate EMI',
    text: 'Calculate EMI for a loan.',
    icon: Calculator,
  },
  {
    label: 'Debit card charges',
    text: 'Explain debit card charges.',
    icon: Receipt,
  },
  {
    label: 'FD rates',
    text: 'Find the official FD interest rates.',
    icon: Landmark,
  },
]

export interface Topic {
  label: string
  question: string
}

/** Sidebar browse list. Broader than the prompt chips. */
export const TOPICS: readonly Topic[] = [
  { label: 'Accounts', question: 'What are the different savings accounts?' },
  { label: 'Fees and charges', question: 'Explain debit card charges.' },
  { label: 'Fixed deposits', question: 'Find the official FD interest rates.' },
  { label: 'Loans', question: 'What documents are required for a personal loan?' },
  { label: 'Eligibility', question: 'What is the eligibility for a personal loan?' },
  { label: 'Forms and documents', question: 'Which forms are needed to open an account?' },
]
