import type { ReviewRow } from './ReviewChangesDialog';

export interface ReviewField<Values> {
  key: keyof Values & string;
  label: string;
  show?: (value: Values[keyof Values]) => string;
}

/** A list joined with commas, a switch On or Off, and nothing as "(empty)". */
export function valueInWords(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(', ') : '(empty)';
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  if (value === null || value === undefined) return '(empty)';
  return String(value).trim() || '(empty)';
}

export function changedRows<Values>(
  fields: ReviewField<Values>[],
  saved: Values,
  draft: Values,
): ReviewRow[] {
  return fields.flatMap(({ key, label, show = valueInWords }) => {
    const current = show(saved[key]);
    const next = show(draft[key]);
    return current === next ? [] : [{ key, label, current, next }];
  });
}
