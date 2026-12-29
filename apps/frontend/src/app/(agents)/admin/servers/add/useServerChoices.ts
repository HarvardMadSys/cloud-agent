'use client';

import { useCallback, useEffect, useState } from 'react';

import { usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { SERVERS_REFRESH_MS } from '../../hosts/useServerInventory';
import { serverChoices } from '../../reads/connections';
import { useConnections } from '../../settings/servers/useConnections';

/**
 * What a new server is made of. Another administrator may change it while the form is open, so it
 * is read again on the beat of the Servers page, and as soon as somebody comes back to it.
 */
export function useServerChoices() {
  const connections = useConnections(serverChoices);
  const { poll, reread } = connections;
  /** Why the last of these reads failed: what is shown is from before it. */
  const [behind, setBehind] = useState<string | null>(null);
  const follow = useCallback(async (answer: Promise<unknown>) => {
    try {
      await answer;
      setBehind(null);
    } catch (cause) {
      setBehind(getErrorMessage(cause));
    }
  }, []);
  usePoll(() => follow(poll()), SERVERS_REFRESH_MS, { everyReturn: true });
  useEffect(() => {
    // Another window beside this one does not hide it.
    const focused = () => void follow(poll());
    window.addEventListener('focus', focused);
    return () => window.removeEventListener('focus', focused);
  }, [follow, poll]);
  const error = connections.error ?? behind;
  return {
    ...connections,
    error,
    stale: error !== null && connections.data !== null,
    retry: useCallback(() => void follow(reread()), [follow, reread]),
  };
}

export type ServerConnections = ReturnType<typeof useServerChoices>;
