'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { announceModelConnectionsChanged } from '@/components/features/agents/composer/modelConnectionEvents';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type {
  OperatorModelConnection,
  OperatorModelConnectionList,
} from '@/lib/api/adminOperatorModels';
import type { Message } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';

import { useAgainAfterChange } from '../adminKept';
import { providedConnections } from '../reads/models';
import { isAccessDenied, providedProblem } from './connectionForm';

function withConnection(
  list: OperatorModelConnectionList,
  connection: OperatorModelConnection,
): OperatorModelConnectionList {
  const exists = list.connections.some((item) => item.id === connection.id);
  return {
    ...list,
    connections: exists
      ? list.connections.map((item) => (item.id === connection.id ? connection : item))
      : [...list.connections, connection],
  };
}

/** The connections the deployment provides, and what an answer to a change does to the list. */
export function useConnections(onAccessDenied: () => void) {
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [list, setList] = useState<OperatorModelConnectionList | null>(() =>
    providedConnections.last(account),
  );
  // A key and its values, or the service's words, translated as it is shown.
  const [error, setError] = useState<Message | null>(null);
  const latest = useRef(0);
  const reading = useRef(false);
  const mounted = useMountedRef();

  const load = useCallback(
    async (how: 'read' | 'reread' = 'read') => {
      const sent = (latest.current += 1);
      reading.current = true;
      const current = () => mounted.current && sent === latest.current;
      try {
        const answer = await providedConnections[how](account);
        if (!current()) return;
        setList(answer);
        setError(null);
      } catch (cause) {
        if (!current()) return;
        if (isAccessDenied(cause)) onAccessDenied();
        setError(providedProblem(cause));
      } finally {
        if (sent === latest.current) reading.current = false;
      }
    },
    // Not `t`: a change of language must not read the list again.
    [account, mounted, onAccessDenied],
  );

  useEffect(() => {
    void load();
  }, [load]);
  useAgainAfterChange(() => void load());

  const change = useCallback(
    (next: (current: OperatorModelConnectionList) => OperatorModelConnectionList) => {
      setList((current) => current && next(current));
      announceModelConnectionsChanged();
      // The read on its way may have been answered before the change.
      if (reading.current) void load('reread');
    },
    [load],
  );
  const changed = useCallback(
    (connection: OperatorModelConnection) =>
      change((current) => withConnection(current, connection)),
    [change],
  );
  const removed = useCallback(
    (id: string) =>
      change((current) => ({
        ...current,
        connections: current.connections.filter((item) => item.id !== id),
      })),
    [change],
  );

  return { list, error, load, changed, removed };
}
