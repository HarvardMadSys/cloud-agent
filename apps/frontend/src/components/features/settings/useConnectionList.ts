'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  CONNECTION_CHANGED,
  listModelConnections,
  VERIFICATION_TIMEOUT,
  type ModelConnection,
  type ModelConnectionList,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { accountSession } from '../profile/accountResource';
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

/** Refuses what was pressed on a version of `connection` other than the one now listed. */
function requireListed(data: ModelConnectionList | null, connection: ModelConnection) {
  const now = data?.connections.find((item) => item.id === connection.id);
  if (!now) throw new APIError('NOT_FOUND', 'The connection has been deleted.', 404);
  if (now.updated_at !== connection.updated_at)
    throw new APIError(CONNECTION_CHANGED, 'The connection changed.', 409);
}

/**
 * `list` with an operation's answer in it. Only a create adds a connection: an edit's answer never
 * brings back one deleted meanwhile.
 */
export function withAnswer(
  list: ModelConnectionList,
  answer: ModelConnection,
  created: boolean,
): ModelConnectionList {
  const listed = list.connections.some((item) => item.id === answer.id);
  if (!listed) return created ? { ...list, connections: [...list.connections, answer] } : list;
  const connections = list.connections.map((item) => (item.id === answer.id ? answer : item));
  return { ...list, connections };
}

/**
 * Presses that wait for a list, by session and what they are on, until what they do has ended. One
 * outlives the page it was made on; a press on the next visit lets it end first, so nothing is sent
 * twice.
 */
const waited = new Map<string, Promise<void>>();

/**
 * The owner's connections, read when this mounts and again on `reread` or when something other than
 * `operate` changes them. Until the first answer, `data` is the list this account last saw, and a
 * change waits for the answer, also when the owner leaves the page meanwhile. Mount it anew (`key`)
 * for another account.
 */
export function useConnectionList(account: string | undefined) {
  const [session] = useState(accountSession);
  const signedIn = useCallback(() => session === accountSession(), [session]);
  const [list, setList] = useState<Listed>(() => ({
    data: lastModelAnswer('model-connections', account),
    standing: 'old',
  }));
  const [failed, setFailed] = useState(false);
  // The list as last set, which may not be drawn yet.
  const latest = useRef(list);
  const put = useCallback((next: Listed) => {
    latest.current = next;
    setList(next);
  }, []);
  const setData = useCallback(
    (update: (current: ModelConnectionList | null) => ModelConnectionList | null) =>
      put({ ...latest.current, data: update(latest.current.data) }),
    [put],
  );
  const mark = useCallback(
    (standing: Listed['standing']) => {
      if (latest.current.standing !== 'old') put({ ...latest.current, standing });
    },
    [put],
  );

  // Answers about one connection apply only when nothing else touched it meanwhile; otherwise the
  // list is re-read once they all settle.
  const ops = useRef(new ConnectionOps());
  const mounted = useRef(true);
  const waiting = useRef<{ resolve: () => void; reject: (cause: unknown) => void }[]>([]);
  const release = useCallback(() => {
    waiting.current.splice(0).forEach(({ resolve }) => resolve());
  }, []);
  const reads = useRef({ sent: 0, pending: false });
  const read = useCallback(() => {
    const turn = ++reads.current.sent;
    const version = ops.current.version;
    const sentAt = modelConnectionChanges();
    reads.current.pending = true;
    setFailed(false);
    void listModelConnections()
      .then((data) => {
        if (turn !== reads.current.sent) return;
        const changed = version !== ops.current.version || sentAt !== modelConnectionChanges();
        // With the page left, only a press that waits needs the list as it is now.
        if (changed && signedIn() && (mounted.current || waiting.current.length)) {
          read();
          return;
        }
        reads.current.pending = false;
        if (!changed && signedIn()) put({ data, standing: 'read' });
        if (!mounted.current || !signedIn()) release();
      })
      .catch((cause: unknown) => {
        if (turn !== reads.current.sent) return;
        reads.current.pending = false;
        setFailed(true);
        waiting.current.splice(0).forEach(({ reject }) => reject(cause));
      });
  }, [put, release, signedIn]);
  const reread = useCallback(
    (standing: Listed['standing'] = 'old') => {
      mark(standing);
      if (mounted.current) read();
    },
    [mark, read],
  );
  useEffect(() => {
    mounted.current = true;
    read();
    return () => {
      mounted.current = false;
      // Read, and left before it was drawn.
      if (latest.current.standing !== 'old') release();
    };
  }, [read, release]);
  // Once the list is drawn, so what waited can tell whether its card is still there.
  useEffect(() => {
    if (list.standing !== 'old') release();
  }, [list, release]);

  /**
   * Runs `act`, a press on `subject`, on the list as this visit read it: at once, or when it is
   * read. Rejects when it cannot be read, or the session ended meanwhile.
   */
  const whenRead = useCallback(
    <T>(subject: string, act: (data: ModelConnectionList | null) => Promise<T>): Promise<T> => {
      const key = `${session}:${subject}`;
      const earlier = waited.get(key);
      if (!earlier && latest.current.standing !== 'old') return act(latest.current.data);
      const run = async () => {
        await earlier;
        if (latest.current.standing === 'old') {
          await new Promise<void>((resolve, reject) => {
            waiting.current.push({ resolve, reject });
            if (!reads.current.pending) read();
          });
        }
        if (!signedIn()) throw new Error('The session has ended.');
        return act(latest.current.data);
      };
      const done = run();
      const forget = () => {
        if (waited.get(key) === ended) waited.delete(key);
      };
      const ended: Promise<void> = done.then(forget, forget);
      waited.set(key, ended);
      return done;
    },
    [read, session, signedIn],
  );

  const announcing = useRef(false);
  const operate = useCallback<Operate>(
    async (connection, action) => {
      const send = async () => {
        const ticket = ops.current.begin(connection?.id ?? 'new');
        let outcome: Settlement = 'apply';
        let standing: Listed['standing'] = 'read';
        try {
          const value = await action();
          outcome = ops.current.settle(ticket);
          if (outcome !== 'apply') return undefined;
          // The caller draws the answer. A press that waited for this one may resume before that,
          // and is compared with this version too.
          const { data } = latest.current;
          if (value && data)
            latest.current = { ...latest.current, data: withAnswer(data, value, !connection) };
          return value;
        } catch (cause) {
          outcome = ops.current.settle(ticket);
          standing = standingAfter(cause);
          throw cause;
        } finally {
          if (outcome !== 'apply' && standing === 'read') standing = 'doubted';
          // A failed response may still have committed; ask the server again.
          announcing.current = true;
          announceModelConnectionsChanged();
          announcing.current = false;
          // The last of overlapping operations reads for them all.
          if (outcome === 'refresh' || (outcome === 'apply' && standing === 'old'))
            reread(standing);
          else if (standing !== 'read') mark(standing);
        }
      };
      if (!connection) return send();
      return whenRead(connection.id, async (data) => {
        requireListed(data, connection);
        return send();
      });
    },
    [mark, reread, whenRead],
  );
  useEffect(
    () =>
      onModelConnectionsChanged(() => {
        if (!announcing.current) reread();
      }),
    [reread],
  );

  // The next visit starts from what this one shows, saves included.
  useEffect(() => {
    if (list.data && list.standing === 'read')
      keepModelAnswer('model-connections', account, list.data);
  }, [account, list]);

  /**
   * Says as a toast what the page can no longer say, once the owner has left it. Nothing is said to
   * another account, or once the session has ended.
   */
  const tellElsewhere = useCallback(
    (text: string, cause: unknown) => {
      const switched = cause instanceof APIError && cause.code === 'account_switched';
      if (!mounted.current && signedIn() && !switched) toast.error(text);
    },
    [signedIn],
  );

  return { data: list.data, setData, failed, reread, operate, whenRead, tellElsewhere };
}

export type ConnectionList = ReturnType<typeof useConnectionList>;
