'use client';
// A user's GitHub token is not used once the API address is another one than when they connected.
// The review of that change counts the users with a token, and Save waits for the count.
import { useEffect, useRef, type ComponentProps } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { useRead } from '@/components/providers/useRead';
import { getErrorMessage } from '@/lib/utils/errors';
import { gitHubTokens } from '../reads/settings';
import { countOf } from '../shared';

/** The address as the control plane compares it: a default port or a last slash changes nothing. */
function comparable(address: unknown): string {
  const written = String(address).trim().replace(/\/+$/, '');
  try {
    return new URL(written).href.replace(/\/+$/, '');
  } catch {
    return written;
  }
}

function reconnectSentence(users: number): string {
  if (users === 0) return 'No user has connected GitHub, so nobody has to connect again.';
  return `${countOf(users, 'user has', 'users have')} to connect GitHub again, unless they connected at this address before.`;
}

/** Counts the users whose GitHub token is not used at the address that `change` sets. */
export function GitHubAddressConsequence({
  change,
  after,
  onCounted,
}: ComponentProps<ConsequenceCount>) {
  const stays = comparable(change.from) === comparable(after);
  const { data, error, loading } = useRead(gitHubTokens, [], { active: !stays });
  const users = data?.users;
  const counted = useRef(onCounted);
  counted.current = onCounted;
  // The review waits for a count of each pair of addresses: somebody else may change the old one.
  useEffect(() => {
    if (stays || !loading) counted.current();
  }, [stays, loading, change.from, after]);
  const text = stays
    ? 'The address stays the same, so nobody has to connect GitHub again.'
    : users !== undefined
      ? reconnectSentence(users)
      : error
        ? `Could not count the users who connected GitHub: ${getErrorMessage(error)}`
        : 'Counting users';
  // The note is a warning; only a count of users who connect again keeps that colour.
  return (
    <span role="status" className={!stays && users ? undefined : 'text-secondary'}>
      {text}
    </span>
  );
}
