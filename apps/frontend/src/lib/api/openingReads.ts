// The reads a page sends as it opens, until its change stream says hello. That hello can say that
// nothing changed since, and what was read is then kept (`agentPush.ts`). It cannot say that the
// reads succeeded: one that did not is reported here, and the page then reads everything again.

/**
 * How long after hello a read may stay unanswered. One under way is most often only slow, so it is
 * left alone and not sent twice; one still out after this is taken as lost.
 */
export const OPENING_READ_LOST_MS = 10_000;

/**
 * What a page reads again when it is told that it may have missed changes: its lists, notices, turns
 * with their usage, waiting messages and questions. Another read that is lost is not mended by that.
 */
const READ_AGAIN =
  /^\/v1\/agent\/(conversations|projects|notifications\/[^?]*|jobs\/[^/?]+(\/(usage|thread))?|threads\/[^/?]+\/(messages|questions))(\?|$)/;

let opening = true;
/** Each read that is out. */
const out = new Set<Promise<Response>>();
/** What was asked for and not had since. */
const failed = new Set<string>();
/** The answers whose content may still break off. */
let answers = new WeakMap<Response, string>();
let onLost: (() => void) | null = null;
let lostTimer: ReturnType<typeof setTimeout> | undefined;

function forget(): void {
  clearTimeout(lostTimer);
  onLost = null;
  out.clear();
  failed.clear();
  answers = new WeakMap();
}

function lost(path: string): void {
  failed.add(path);
  const tell = onLost;
  if (!tell) return;
  forget();
  tell();
}

/** A refusal such as 403 or 404 is an answer: asked again, the server would say the same. */
function hasAnswered({ status }: Response): boolean {
  return status < 500 && status !== 408 && status !== 429;
}

export function noteOpeningRead(
  path: string,
  answer: Promise<Response>,
  signal?: AbortSignal | null,
): void {
  if (!opening || !READ_AGAIN.test(path)) return;
  out.add(answer);
  /** False when nobody waits for this read any more. */
  const settle = () => {
    if (!out.delete(answer)) return false;
    if (onLost && out.size === 0) clearTimeout(lostTimer);
    return true;
  };
  answer.then(
    (response) => {
      if (!settle()) return;
      if (!hasAnswered(response)) return lost(path);
      failed.delete(path);
      answers.set(response, path);
    },
    () => {
      // Its reader took it back, and reads again if it still wants it.
      if (settle() && !signal?.aborted) lost(path);
    },
  );
}

/** The content of `response` broke off, or its reader took it back. */
export function noteBrokenAnswer(response: Response, cause: unknown): void {
  const path = answers.get(response);
  if (path === undefined || (cause instanceof Error && cause.name === 'AbortError')) return;
  lost(path);
}

/**
 * The page is open: later reads are not watched. Returns whether it was opening until now, so that
 * its reads can be kept with `onOpeningReadLost`.
 */
export function endOpening(): boolean {
  const was = opening;
  opening = false;
  return was;
}

/** Call `listener` once if a read of the opening failed, fails, or stays unanswered. */
export function onOpeningReadLost(listener: () => void): void {
  if (failed.size > 0) {
    forget();
    listener();
    return;
  }
  onLost = listener;
  if (out.size > 0) lostTimer = setTimeout(() => lost(''), OPENING_READ_LOST_MS);
}

/** Everything is read again anyway, or the page is left. */
export function dropOpeningReads(): void {
  if (!opening) forget();
}

/** For tests: the page opens anew. */
export function resetOpeningReads(): void {
  forget();
  opening = true;
}
