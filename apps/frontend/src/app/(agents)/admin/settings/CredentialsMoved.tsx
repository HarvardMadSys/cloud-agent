'use client';
// A cloud account's credential and a user's GitHub token are saved apart from the address they are
// sent to, so a new address gets them without anyone entering them again. The review of such a
// change says how many, and Save waits for the count.
import { useEffect, useRef, useState } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { countGitHubTokens } from '@/lib/api/accountAdmin';
import { getComputeConnections } from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

interface Credentials {
  count: (signal: AbortSignal) => Promise<number>;
  /** Whose they are, for the time before the count and for one that fails. */
  what: string;
  says: (count: number) => string;
}

function credentialsMoved({ count, what, says }: Credentials): ConsequenceCount {
  return function CredentialsMoved({ onCounted }) {
    const [answer, setAnswer] = useState<{ count: number } | { error: string }>();
    const counted = useRef(onCounted);
    useEffect(() => {
      counted.current = onCounted;
    });
    useEffect(() => {
      const controller = new AbortController();
      count(controller.signal)
        .then(
          (count) => ({ count }),
          (cause: unknown) => ({ error: getErrorMessage(cause) }),
        )
        .then((next) => {
          if (controller.signal.aborted) return;
          setAnswer(next);
          counted.current();
        });
      return () => controller.abort();
    }, []);
    const found = answer && 'count' in answer ? answer.count : null;
    let text = `Counting ${what}`;
    if (answer && 'error' in answer) text = `Could not count ${what}: ${answer.error}`;
    else if (found !== null) text = says(found);
    // The note is a warning; one that says nothing is sent does not keep that colour.
    return (
      <span role="status" className={found ? undefined : 'text-secondary'}>
        {text}
      </span>
    );
  };
}

export const CloudLabAccountsMoved = credentialsMoved({
  count: async (signal) => {
    const { connections } = await getComputeConnections(signal);
    return connections.filter(({ provider_id }) => provider_id === 'cloudlab').length;
  },
  what: 'the CloudLab accounts whose credentials go to this address',
  says: (count) => {
    if (!count) return 'No CloudLab account is saved, so no credential goes to this address.';
    return count === 1
      ? 'The credential of 1 CloudLab account goes to this address.'
      : `The credentials of ${count} CloudLab accounts go to this address.`;
  },
});

export const GitHubTokensMoved = credentialsMoved({
  count: countGitHubTokens,
  what: 'the users whose GitHub tokens go to this address',
  says: (count) => {
    if (!count) return 'No user has a GitHub token saved, so none goes to this address.';
    return count === 1
      ? 'The GitHub token of 1 user goes to this address.'
      : `The GitHub tokens of ${count} users go to this address.`;
  },
});
