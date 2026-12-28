import '@/lib/i18n/dictionaries/forkRefused';
import { ENGLISH } from '@/lib/i18n/english';
import { failure, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

/** The key of the service's own sentence about a fork it did not make. */
export function forkRefused(cause: unknown): TranslationKey | undefined {
  if (!(cause instanceof APIError)) return undefined;
  return (Object.keys(ENGLISH) as TranslationKey[]).find(
    (key) => key.startsWith('fork.refused.') && ENGLISH[key] === cause.message,
  );
}

/** What a failed fork says, in the reader's language where the sentence is known. */
export function forkFailure(cause: unknown): Message {
  const key = forkRefused(cause);
  return key ? { key } : failure(cause, 'conversationPage.forkFailed');
}
