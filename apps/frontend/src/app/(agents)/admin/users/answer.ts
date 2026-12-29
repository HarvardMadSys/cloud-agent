// For a change that must not be sent twice unseen: how long its answer may take, and what is known
// when none came.
import type { AccountEntry } from '@/lib/api/accounts';
import { APIError, noAnswer } from '@/lib/utils/errors';

import { account } from '../reads/users';

/** How long one request may go without an answer. */
export const ANSWER_MS = 30_000;

/** A request whose answer never came: it may have been done all the same. */
export class AnswerLost extends Error {
  /** `waited`: until the end of its time, and the connection did not end before. */
  constructor(readonly waited: boolean) {
    super('No answer');
  }
}

/** What stands before the service gave up on it, or could not reach it. */
const atTheGateway = (cause: unknown) =>
  cause instanceof APIError && (cause.statusCode === 502 || cause.statusCode === 504);

/** Sends one request with a limit on its time, and throws `AnswerLost` where no answer came. */
export async function answered<T>(send: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const limit = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const over = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      limit.abort();
      reject(new AnswerLost(true));
    }, ANSWER_MS);
  });
  try {
    return await Promise.race([send(limit.signal), over]);
  } catch (cause) {
    if (limit.signal.aborted) throw new AnswerLost(true);
    if (noAnswer(cause) || atTheGateway(cause)) throw new AnswerLost(false);
    throw cause;
  } finally {
    clearTimeout(timer);
  }
}

/** The account as it is after a lost answer, or null where it cannot be read either. */
export const accountNow = (id: string): Promise<AccountEntry | null> =>
  // Read anew, whatever the page has.
  answered(() => account.read(undefined, id)).then(
    (read) => read.account,
    () => null,
  );
