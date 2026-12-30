// What the state of a saved cloud account or SSH key says, where one is chosen.
import type { ComputeConnection } from '@/lib/api/compute';

/** The state of an account whose token was entered for another address than there is now. */
const NEEDS_TOKEN = 'needs_token';
/** What the choice of an account says of one that its provider would not take, by its state. */
export const UNUSABLE: Record<string, string> = {
  rejected: 'refused',
  [NEEDS_TOKEN]: 'token needed',
};

/** Why an account or a key cannot be chosen. Only one that passed its last check can. */
export const unchecked = ({ status }: ComputeConnection): string | undefined =>
  status === 'verified' ? undefined : (UNUSABLE[status] ?? 'not checked');

export const needsToken = ({ status }: ComputeConnection) => status === NEEDS_TOKEN;

/** What an administrator has to do before the account or the key can be used. */
export function toDoFirst(connection: ComputeConnection): string | null {
  const { status, name } = connection;
  if (status === 'verified') return null;
  return needsToken(connection) ? `Enter the token of ${name} again.` : `Check ${name} first.`;
}

/** The accounts that wait for their tokens, in a sentence. */
export function tokensNeeded(accounts: readonly ComputeConnection[]): string | null {
  const names = accounts.filter(needsToken).map(({ name }) => name);
  if (!names.length) return null;
  return names.length === 1
    ? `${names[0]} needs its token again.`
    : `${names.length} accounts need their tokens again: ${names.join(', ')}.`;
}
