/**
 * The caller's registered widgets.
 *
 * Only enough of `GET /api/v1/widgets` to generate a correct integration
 * snippet: the embed demo needs a real `public_id` and nothing else. The id is
 * public by design — it goes in a `<script>` tag on a customer's page — so
 * rendering it is not a disclosure. The row's internal `id`, origins and
 * revision are deliberately not decoded here; a screen that needs them should
 * say so by widening this type.
 */
import { requestJson, type RequestOptions } from './client'

export interface WidgetSummary {
  /** The embed id. Public, not a secret. */
  publicId: string
  name: string
}

function decodeWidgetPage(body: unknown): WidgetSummary[] {
  if (typeof body !== 'object' || body === null) {
    throw new Error('widgets: expected an object')
  }
  const items = (body as Record<string, unknown>).items
  if (!Array.isArray(items)) throw new Error('widgets.items: expected an array')

  return items.map((item, index) => {
    if (typeof item !== 'object' || item === null) {
      throw new Error(`widgets.items[${index}]: expected an object`)
    }
    const row = item as Record<string, unknown>
    if (typeof row.public_id !== 'string') {
      throw new Error(`widgets.items[${index}].public_id: expected a string`)
    }
    return {
      publicId: row.public_id,
      name: typeof row.name === 'string' ? row.name : '',
    }
  })
}

export function listWidgets(options?: RequestOptions): Promise<WidgetSummary[]> {
  return requestJson('/v1/widgets', { method: 'GET' }, decodeWidgetPage, options)
}
