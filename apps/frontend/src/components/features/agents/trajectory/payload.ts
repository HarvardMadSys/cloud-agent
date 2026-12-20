// Readers for a stored event's payload, whose fields the API leaves untyped.

/** Whether a value is a record: an object that is neither null nor an array. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** The value when it is a record, and an empty record otherwise. */
export function asRecord(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {};
}

/**
 * A string as it is, a number or boolean spelled out, and any other value as
 * JSON. Null, undefined and a value `JSON.stringify` throws on, such as a
 * cycle, read as empty.
 */
export function asText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (value === null || value === undefined) return '';
  try {
    return JSON.stringify(value);
  } catch {
    return '';
  }
}

/** Whether a payload says its content was cut short. */
export function isTruncatedPayload(payload: Record<string, unknown>): boolean {
  return payload.truncated === true || typeof payload.truncation_notice === 'string';
}
