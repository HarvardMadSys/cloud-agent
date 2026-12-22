// An id cut to fit beside a name, kept from its end.
//
// Account ids are ULIDs: their first ten characters are the time the account
// was made, so accounts imported in one batch share their start, and an id cut
// after its first eight characters names several accounts at once. The last
// characters are the random part, which tells them apart.

/** Characters kept from the end of a long id. */
const KEPT = 6;

/**
 * An id as short text, `…K8W9YZ`: its last six characters after an ellipsis.
 * An id of up to ten characters is shown whole, since cutting it saves little.
 * Pages that show an id on purpose (a copy field, a record's details) show it
 * in full instead.
 */
export function shortId(id: string): string {
  return id.length > 10 ? `…${id.slice(-KEPT)}` : id;
}
