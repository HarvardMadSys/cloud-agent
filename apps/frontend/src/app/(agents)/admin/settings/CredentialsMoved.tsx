'use client';
// A cloud account's token and a user's GitHub token are used only at the address they were entered
// for. The review of a new address says how many are entered again, and Save waits for the count.
import { useEffect, useRef, useState } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getErrorMessage } from '@/lib/utils/errors';

import { computeConnections } from '../reads/servers';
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

interface Credentials {
  /** Reads it now: one that was kept may be from before the last account. */
  count: (account: string | undefined) => Promise<number>;
  counting: string;
  /** What could not be counted. */
  what: string;
  /** What follows from the same address, written another way. */
  same: string;
  says: (count: number) => string;
}

function credentialsMoved({ count, counting, what, same, says }: Credentials): ConsequenceCount {
  return function CredentialsMoved({ change, after, onCounted }) {
    const account = useSignedInAccount();
    const { from } = change;
    const stays = comparable(from) === comparable(after);
    const [answer, setAnswer] = useState<{ count: number } | { error: string }>();
    const counted = useRef(onCounted);
    useEffect(() => {
      counted.current = onCounted;
    });
    // Another address, before or after, is another question to the review, which waits for each.
    useEffect(() => {
      if (stays) {
        counted.current();
        return undefined;
      }
      let gone = false;
      setAnswer(undefined);
      count(account)
        .then(
          (count) => ({ count }),
          (cause: unknown) => ({ error: getErrorMessage(cause) }),
        )
        .then((next) => {
          if (gone) return;
          setAnswer(next);
          counted.current();
        });
      return () => {
        gone = true;
      };
    }, [account, from, after, stays]);
    const found = !stays && answer && 'count' in answer ? answer.count : null;
    let text = counting;
    if (stays) text = same;
    else if (answer && 'error' in answer) text = `Could not count ${what}: ${answer.error}`;
    else if (found !== null) text = says(found);
    // The note is a warning; one that says nobody has to do anything does not keep that colour.
    return (
      <span role="status" className={found ? undefined : 'text-secondary'}>
        {text}
      </span>
    );
  };
}

export const CloudLabAccountsMoved = credentialsMoved({
  count: async (account) => {
    const { connections } = await computeConnections.reread(account);
    return connections.filter(({ provider_id }) => provider_id === 'cloudlab').length;
  },
  counting: 'Counting accounts',
  what: 'the CloudLab accounts',
  same: 'The address stays the same, so no CloudLab account needs its token again.',
  says: (count) => {
    if (!count) return 'No CloudLab account is saved, so none needs its token again.';
    return count === 1
      ? '1 CloudLab account needs its token again, unless it was entered for this address.'
      : `${count} CloudLab accounts need their tokens again, unless they were entered for this address.`;
  },
});

export const GitHubTokensMoved = credentialsMoved({
  count: async (account) => (await gitHubTokens.reread(account)).users,
  counting: 'Counting users',
  what: 'the users who connected GitHub',
  same: 'The address stays the same, so nobody has to connect GitHub again.',
  says: (count) => {
    if (!count) return 'No user has connected GitHub, so nobody has to connect again.';
    return `${countOf(count, 'user has', 'users have')} to connect GitHub again, unless they connected at this address before.`;
  },
});
