// The conversation's event log, kept as ascending-id rows that are never rewritten.

/** How long streamed frames wait before one state update is committed. */
export const STREAM_BATCH_MS = 100;

/**
 * `current` and `added`, both ascending as the server and the stream deliver them, merged with
 * `added` winning a duplicate.
 */
export function mergeEventRows<T extends { id: number }>(current: T[], added: readonly T[]): T[] {
  if (!added.length) return current;
  const last = current[current.length - 1];
  if (!last || added[0].id > last.id) return current.concat(added);
  const rows: T[] = [];
  let left = 0;
  let right = 0;
  while (left < current.length || right < added.length) {
    const older = current[left];
    const newer = added[right];
    if (newer === undefined || (older !== undefined && older.id < newer.id)) {
      rows.push(older);
      left += 1;
    } else if (older === undefined || newer.id < older.id) {
      rows.push(newer);
      right += 1;
    } else {
      rows.push(newer);
      left += 1;
      right += 1;
    }
  }
  return rows;
}
