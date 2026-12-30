'use client';
// A cloud account's token and a user's GitHub token go only to the address they were entered for:
// a new address needs them again. The review of such a change says how many, and Save waits for the
// count.
import { useEffect, useRef, useState } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getErrorMessage } from '@/lib/utils/errors';

import { computeConnections } from '../reads/servers';
import { gitHubTokenUsers } from '../reads/settings';

interface Credentials {
  /** Reads it now: one that was kept may be from before the last account. */
  count: (account: string | undefined) => Promise<number>;
  /** Who has to do something, for the time before the count and for one that fails. */
  what: string;
  says: (count: number) => string;
}

function credentialsMoved({ count, what, says }: Credentials): ConsequenceCount {
  return function CredentialsMoved({ onCounted }) {
    const account = useSignedInAccount();
    const [answer, setAnswer] = useState<{ count: number } | { error: string }>();
    const counted = useRef(onCounted);
    useEffect(() => {
      counted.current = onCounted;
    });
    useEffect(() => {
      let gone = false;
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
    }, [account]);
    const found = answer && 'count' in answer ? answer.count : null;
    let text = `Counting ${what}`;
    if (answer && 'error' in answer) text = `Could not count ${what}: ${answer.error}`;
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
  what: 'the CloudLab accounts that need their tokens again',
  says: (count) => {
    if (!count) return 'No CloudLab account is saved, so none needs its token again.';
    return count === 1
      ? '1 CloudLab account needs its token again, unless it was entered for this address.'
      : `${count} CloudLab accounts need their tokens again, unless they were entered for this address.`;
  },
});

export const GitHubTokensMoved = credentialsMoved({
  count: gitHubTokenUsers.reread,
  what: 'the users who have to connect GitHub again',
  says: (count) => {
    if (!count) return 'No user has connected GitHub, so none has to connect again.';
    const who = count === 1 ? '1 user has' : `${count} users have`;
    return `${who} to connect GitHub again, unless they connected at this address before.`;
  },
});
