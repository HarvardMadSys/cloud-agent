// Pairing a tool call with its result, for a read that sees all of an attempt's records at once.
// The adapter folds records as they arrive and counts them itself (`adapt/transcriptFold.ts`), by
// the same rule.

/** Each call key's call records counted, and its results in record order. */
export interface ToolPairing<E> {
  callCounts: Map<string, number>;
  resultsByCall: Map<string, E[]>;
}

/** The key a record pairs on, or an empty string when it is not a call (or not a result). */
type PairKey<E> = (event: E) => string;

/**
 * Index calls and results by the key each names. Key them within their attempt: a retried turn
 * repeats its tool ids, so the same id once in each of two attempts is two calls.
 *
 * A call key recorded on more than one call, or answered more than once, is unverified (see
 * `pairingUnverified`): which result belongs to which call cannot be told, so such a call takes no
 * result, and no status, failure or duration is made up from one.
 */
export function pairToolCalls<E>(
  events: readonly E[],
  callKey: PairKey<E>,
  resultKey: PairKey<E>,
): ToolPairing<E> {
  const callCounts = new Map<string, number>();
  const resultsByCall = new Map<string, E[]>();
  for (const event of events) {
    const call = callKey(event);
    if (call) callCounts.set(call, (callCounts.get(call) ?? 0) + 1);
    const answered = resultKey(event);
    if (!answered) continue;
    // In place: copying the group for each result is quadratic in a long run's results.
    const results = resultsByCall.get(answered);
    if (results) results.push(event);
    else resultsByCall.set(answered, [event]);
  }
  return { callCounts, resultsByCall };
}

/** True when the key's call is recorded more than once or answered more than once. */
function pairingUnverified<E>(pairing: ToolPairing<E>, key: string): boolean {
  return (
    (pairing.callCounts.get(key) ?? 0) > 1 || (pairing.resultsByCall.get(key)?.length ?? 0) > 1
  );
}

/** The key's one result, when the pairing is verified. */
export function pairedResult<E>(pairing: ToolPairing<E>, key: string): E | undefined {
  return pairingUnverified(pairing, key) ? undefined : pairing.resultsByCall.get(key)?.[0];
}
