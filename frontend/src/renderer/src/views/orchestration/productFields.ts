/** A product's data in a person's words: the fields' names, their values, and what changed between two states. */
import { PRODUCT_FIELDS } from '../../../../shared/orchestration'
import { quantityText, type FieldChange, type Quantity } from './api'

const LABEL = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.label]))

export function fieldLabel(key: string): string {
  if (key === 'category_hints') return 'Category'
  if (key.startsWith('extra.')) return key.slice(6)
  // A delivered cell the import could not read, apart from the field's value.
  if (key.startsWith('unread.')) return `${fieldLabel(key.slice(7))} (not read)`
  return LABEL.get(key) ?? key
}

export function fieldText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) return value.join(' › ')
  if (typeof value === 'object' && 'value' in (value as object)) return quantityText(value as Quantity)
  return String(value)
}

/** The fields one by one, the list's own columns among them; cells that could not be read are left out. */
export function fieldRows(fields: Record<string, unknown>): (readonly [string, unknown])[] {
  return Object.entries(fields).flatMap(([k, v]) =>
    k === 'unread'
      ? []
      : k === 'extra' && v && typeof v === 'object'
        ? Object.entries(v as Record<string, unknown>).map(([label, x]) => [`extra.${label}`, x] as const)
        : [[k, v] as const]
  )
}

export const changeText = (c: FieldChange): string =>
  `${fieldLabel(c.field)}: ${fieldText(c.before)} → ${fieldText(c.after)}`
