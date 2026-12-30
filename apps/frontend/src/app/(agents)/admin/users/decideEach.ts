// The requests behind a decision about several accounts, one after another.
import { updateAccount, type AccountEntry } from '@/lib/api/accounts';
import type { Translator } from '@/lib/i18n/translate';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { answered, AnswerLost } from './answer';

export type Decision = 'approve' | 'reject';

export interface Failure {
  account: AccountEntry;
  why: string;
}

export interface Outcome {
  done: AccountEntry[];
  failed: Failure[];
  notTried: AccountEntry[];
  /** Why the rest was not tried, where the server says that the reader may not go on. */
  refused: 'access' | 'session' | null;
}

function whyNot(cause: unknown, t: Translator): string {
  // It may still have been done.
  if (cause instanceof AnswerLost) return t('adminAccounts.many.noAnswer');
  return cause instanceof APIError && cause.code === 'version_conflict'
    ? t('adminAccounts.many.changed')
    : getErrorMessage(cause);
}

function refusal(cause: unknown): Outcome['refused'] {
  if (!(cause instanceof APIError)) return null;
  if (cause.statusCode === 401) return 'session';
  return cause.statusCode === 403 ? 'access' : null;
}

/**
 * Decides one account after another, each at the version it has here. It tries no more of them once
 * access is refused, once one goes unanswered, since the next would wait as long, and once `left`.
 */
export async function decideEach(
  accounts: AccountEntry[],
  decision: Decision,
  reason: string,
  t: Translator,
  left: () => boolean,
): Promise<Outcome> {
  const outcome: Outcome = { done: [], failed: [], notTried: [], refused: null };
  let over = false;
  for (const account of accounts) {
    if (over || left()) {
      outcome.notTried.push(account);
      continue;
    }
    try {
      await answered((signal) => updateAccount(account, decision, reason, signal));
      outcome.done.push(account);
    } catch (cause) {
      outcome.refused = refusal(cause);
      over = outcome.refused !== null || (cause instanceof AnswerLost && cause.waited);
      outcome.failed.push({ account, why: whyNot(cause, t) });
    }
  }
  return outcome;
}
