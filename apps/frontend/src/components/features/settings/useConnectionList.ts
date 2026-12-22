'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  CONNECTION_CHANGED,
  listModelConnections,
  VERIFICATION_TIMEOUT,
  type ModelConnectionList,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { ConnectionOps, type Operate, type Settlement } from './connectionOps';
import {
  keepModelAnswer,
  lastModelAnswer,
  modelConnectionChanges,
  onModelConnectionsChanged,
} from './lastModelAnswers';

interface Listed {
  data: ModelConnectionList | null;
  /**
   * `old`: from the last visit, or changed elsewhere since it was read. It is being read again, and
   * a change waits for that. `doubted`: read on this visit, but how a change since then ended is
   * not known, so it is not kept for the next one.
   */
  standing: 'old' | 'read' | 'doubted';
}

/** What a failed change says of the list: it is out of date, it may be, or nothing was saved. */
function standingAfter(cause: unknown): Listed['standing'] {
  const status = cause instanceof APIError ? cause.statusCode : undefined;
  if (status === undefined) return 'doubted';
  const { code } = cause as APIError;
  if (status === 404 || code === CONNECTION_CHANGED) return 'old';
  return status >= 500 && code !== VERIFICATION_TIMEOUT ? 'doubted' : 'read';
}

/**
 * The owner's connections, read when this mounts and again on `reread` or when something other than
 * `operate` changes them. Until the first answer, `data` is the list this account last saw, and a
 * change waits for the answer. Mount it anew (`key`) for another account.
 */
export function useConnectionList(account: string | undefined) {
  const [list, setList] = useState<Listed>(() => ({
    data: lastModelAnswer('model-connections', account),
    standing: 'old',
  }));
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const reading = useRef(false);
  const mark = useCallback((standing: Listed['standing']) => {
    setList((current) => (current.standing === 'old' ? current : { ...current, standing }));
  }, []);
  const reread = useCallback(
    (standing: Listed['standing'] = 'old') => {
      mark(standing);
      setReload((value) => value + 1);
    },
    [mark],
  );
  const setData = useCallback(
    (update: (current: ModelConnectionList | null) => ModelConnectionList | null) =>
      setList((current) => ({ ...current, data: update(current.data) })),
    [],
  );

  // What a change waits for while the list is old: the next answer, once it is drawn.
  const latest = useRef(list);
  const waiting = useRef<{ resolve: () => void; reject: (cause: unknown) => void }[]>([]);
  useEffect(() => {
    latest.current = list;
    if (list.standing !== 'old') waiting.current.splice(0).forEach(({ resolve }) => resolve());
  }, [list]);
  /** The list as this visit read it; rejects when it cannot be read. */
  const current = useCallback(async () => {
    if (latest.current.standing === 'old') {
      await new Promise<void>((resolve, reject) => {
        waiting.current.push({ resolve, reject });
        if (!reading.current) reread();
      });
    }
    return latest.current.data;
  }, [reread]);

  // Answers about one connection apply only when nothing else touched it meanwhile; otherwise the
  // list is re-read once they all settle.
  const ops = useRef(new ConnectionOps());
  const announcing = useRef(false);
  const operate = useCallback<Operate>(
    async (id, action, from) => {
      if (id !== 'new') {
        if (latest.current.standing === 'old') await current();
        const now = latest.current.data?.connections.find((item) => item.id === id);
        if (!now || (from !== undefined && now.updated_at !== from))
          throw new APIError(CONNECTION_CHANGED, 'The connection changed.', 409);
      }
      const ticket = ops.current.begin(id);
      let outcome: Settlement = 'apply';
      let standing: Listed['standing'] = 'read';
      try {
        const value = await action();
        outcome = ops.current.settle(ticket);
        return outcome === 'apply' ? value : undefined;
      } catch (cause) {
        outcome = ops.current.settle(ticket);
        standing = standingAfter(cause);
        throw cause;
      } finally {
        if (outcome !== 'apply' && standing === 'read') standing = 'doubted';
        // The last of overlapping operations reads for them all.
        if (outcome === 'refresh' || (outcome === 'apply' && standing === 'old')) reread(standing);
        else if (standing !== 'read') mark(standing);
        // A failed response may still have committed; ask the server again.
        announcing.current = true;
        announceModelConnectionsChanged();
        announcing.current = false;
      }
    },
    [current, mark, reread],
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
    reading.current = true;
    setFailed(false);
    void listModelConnections()
      .then((data) => {
        if (!active) return;
        if (version !== ops.current.version) {
          setReload((value) => value + 1);
          return;
        }
        // Changed elsewhere: the read that follows is under way.
        if (sentAt !== modelConnectionChanges()) return;
        reading.current = false;
        // A later mutation can be queued in the same React batch.
        setList((shown) => (version === ops.current.version ? { data, standing: 'read' } : shown));
      })
      .catch((cause: unknown) => {
        if (!active) return;
        reading.current = false;
        setFailed(true);
        waiting.current.splice(0).forEach(({ reject }) => reject(cause));
      });
    return () => {
      active = false;
    };
  }, [reload]);

  // The next visit starts from what this one shows, saves included.
  useEffect(() => {
    if (list.data && list.standing === 'read')
      keepModelAnswer('model-connections', account, list.data);
  }, [account, list]);

  return { data: list.data, setData, failed, reread, operate, current };
}

export type ConnectionList = ReturnType<typeof useConnectionList>;
