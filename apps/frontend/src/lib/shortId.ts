const KEPT = 6;

/**
 * `…K8W9YZ`: the end, because account ids are ULIDs, whose first ten characters are the time and so
 * shared by accounts imported in one batch.
 */
export function shortId(id: string): string {
  return id.length > 10 ? `…${id.slice(-KEPT)}` : id;
}
