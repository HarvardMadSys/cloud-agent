'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { listModelConnections, type ModelConnectionList } from '@/lib/api/modelConnections';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { ConnectionOps, type Operate, type Settlement } from './connectionOps';
import {
  keepModelAnswer,
  lastModelAnswer,
  modelConnectionChanges,
  onModelConnectionsChanged,
} from './lastModelAnswers';

/**
 * The owner's connections, read when this mounts and again on `reread` or when something other than
 * `operate` changes them. Until the first answer, `data` is the list this account last saw. Mount
 * it anew (`key`) for another account.
 */
export function useConnectionList(account: string | undefined) {
  const [data, setData] = useState<ModelConnectionList | null>(() =>
    lastModelAnswer('model-connections', account),
  );
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const reread = useCallback(() => setReload((value) => value + 1), []);

  // Answers about one connection apply only when nothing else touched it meanwhile; otherwise the
  // list is re-read once they all settle.
  const ops = useRef(new ConnectionOps());
  const announcing = useRef(false);
  const operate = useCallback<Operate>(
    async (id, action) => {
      const ticket = ops.current.begin(id);
      let outcome: Settlement | undefined;
      try {
        const value = await action();
        outcome = ops.current.settle(ticket);
        return outcome === 'apply' ? value : undefined;
      } catch (cause) {
        outcome = ops.current.settle(ticket);
        throw cause;
      } finally {
        if (outcome === 'refresh') reread();
        // A failed response may still have committed; ask the server again.
        announcing.current = true;
        announceModelConnectionsChanged();
        announcing.current = false;
      }
    },
    [reread],
  );
  useEffect(
    () =>
      onModelConnectionsChanged(() => {
        if (!announcing.current) reread();
      }),
    [reread],
  );

  useEffect(() => {
    let active = true;
    const version = ops.current.version;
    const sentAt = modelConnectionChanges();
    setFailed(false);
    void listModelConnections()
      .then((value) => {
        if (!active) return;
        if (version !== ops.current.version) {
          reread();
          return;
        }
        // Changed elsewhere: the read that follows is under way.
        if (sentAt !== modelConnectionChanges()) return;
        // A later mutation can be queued in the same React batch.
        setData((current) => (version === ops.current.version ? value : current));
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [reload, reread]);

  // The next visit starts from what this one shows, saves included.
  useEffect(() => {
    if (data) keepModelAnswer('model-connections', account, data);
  }, [account, data]);

  return { data, setData, failed, reread, operate };
}

export type ConnectionList = ReturnType<typeof useConnectionList>;
