/**
 * Which banking workflows the backend can actually serve.
 *
 * This registry exists so that availability is a declared property of a
 * workflow rather than a state some component remembers to render.
 *
 * ## How this was determined
 *
 * By reading the mounted router, not by assumption. `apps/api/app/api/v1/
 * router.py` includes: health, sources, admin, documents, retrieval, answers
 * and **assistant**.
 *
 * `POST /api/v1/assistant/query` routes a question to a workflow with a
 * deterministic classifier and serves every entry below — including the EMI
 * and FD calculators, which compute server-side with exact `Decimal`
 * arithmetic. There is no separate `/calculators/*` route and none is needed:
 * a calculation is requested in the same call as any other question, with the
 * optional `calculation` block carrying explicit inputs.
 *
 * Nothing here is marked unavailable today. `not_implemented` is kept in the
 * type because the honest unavailable state is the thing this registry is
 * for, and the next workflow to be designed will need it before it is built.
 */
import {
  Calculator,
  FileSearch,
  GitCompare,
  Landmark,
  Link2,
  MessagesSquare,
  ShieldQuestion,
  type LucideIcon,
} from 'lucide-react'

export type WorkflowAvailability =
  /** Served by an endpoint that exists and is integrated. */
  | 'available'
  /** Implemented in backend source but not mounted on any route. */
  | 'not_implemented'

export interface WorkflowDefinition {
  id: string
  label: string
  description: string
  icon: LucideIcon
  availability: WorkflowAvailability
  /** For `not_implemented`: what is missing, stated precisely. */
  missingEndpoint?: string
  /** A question that exercises this workflow. */
  sampleQuestion?: string
}

export const WORKFLOWS: readonly WorkflowDefinition[] = [
  {
    id: 'general',
    label: 'General questions',
    description: 'Fees, rates, terms and product details from published documents.',
    icon: MessagesSquare,
    availability: 'available',
    sampleQuestion: 'Explain debit card charges.',
  },
  {
    id: 'discovery',
    label: 'Product discovery',
    description: 'Find which products exist and what distinguishes them.',
    icon: FileSearch,
    availability: 'available',
    sampleQuestion: 'What are the different savings accounts?',
  },
  {
    id: 'comparison',
    label: 'Compare products',
    description:
      'A comparison table built from retrieved documents. Anything the sources did not state is marked, never left blank.',
    icon: GitCompare,
    availability: 'available',
    sampleQuestion: 'Compare savings account options.',
  },
  {
    id: 'eligibility',
    label: 'Eligibility and documents',
    description: 'What is required to apply, as published.',
    icon: ShieldQuestion,
    availability: 'available',
    sampleQuestion: 'What documents are required for a personal loan?',
  },
  {
    id: 'official_links',
    label: 'Official pages and forms',
    description: 'Links are shown only when a source document carries a real URL.',
    icon: Link2,
    availability: 'available',
    // Must actually reach the `official_link` workflow. The router keys on
    // asking for a *page or form* — "find the official FD rates" is a rates
    // question and routes to the grounded FAQ, which would have made this
    // button advertise a workflow it never reached.
    sampleQuestion: 'Where is the official application form for a savings account?',
  },
  {
    id: 'emi',
    label: 'EMI calculator',
    description:
      'Exact server-side arithmetic. The rate is the one you supply — AUra will not assume a bank rate.',
    icon: Calculator,
    availability: 'available',
    sampleQuestion: 'Calculate EMI for a loan of 500000 at 10.5% for 60 months.',
  },
  {
    id: 'fd',
    label: 'Fixed deposit calculator',
    description:
      'Maturity value for a deposit amount, rate and tenure, computed server-side.',
    icon: Landmark,
    availability: 'available',
    sampleQuestion: 'What is the maturity of a 100000 FD at 7.25% for 24 months?',
  },
]

export function workflowById(id: string): WorkflowDefinition | undefined {
  return WORKFLOWS.find((workflow) => workflow.id === id)
}
