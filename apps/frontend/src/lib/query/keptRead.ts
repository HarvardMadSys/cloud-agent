import { CancelledError, type QueryKey } from '@tanstack/react-query';
import { appQueryClient } from './appQueryClient';

type Account = string | undefined;

/**
 * How long a view that opens joins a read already under way. After that it sends its own, so that
 * one stalled request does not hold up every later visit.
 */
export const JOIN_READ_MS = 10_000;

export interface KeptRead<T, A extends readonly unknown[]> {
  /** The last answer, or null. It may be out of date: show it, and `read` again. */
  last: (account: Account, ...args: A) => T | null;
  /** How long ago the last answer came, in milliseconds. */
  age: (account: Account, ...args: A) => number;
  /** Takes an answer that came another way, such as a save's, ahead of a read under way. */
  keep: (account: Account, answer: T, ...args: A) => void;
  /** For a view that opens. It joins a read under way, and ends even when the view has gone. */
  read: (account: Account, ...args: A) => Promise<T>;
  /** After a change: drops a read under way, which may hold what was there before it. */
  reread: (account: Account, ...args: A) => Promise<T>;
  /** Reads ahead of the view, where nothing is kept yet. A failure is left to the view. */
  preload: (account: Account, ...args: A) => Promise<T | null>;
}

/**
 * A read whose last answer its view shows at once on the next visit, while it reads again. The
 * answers are in the app's query cache, under `name` and the account they were read for, and a
 * change of session empties it. Without an account nothing is kept, and each read asks the server.
 */
export function keptRead<T, A extends readonly unknown[] = []>(
  name: string,
  load: (signal: AbortSignal, ...args: A) => Promise<T>,
): KeptRead<T, A> {
  const keyOf = (account: string, ...args: A): QueryKey => [name, account, ...args];
  // No view watches an answer between two visits, which may be hours apart.
  appQueryClient.setQueryDefaults([name], { gcTime: Infinity });

  /** When the read under way was sent, by key. */
  const sent = new Map<string, number>();

  const last = (account: Account, ...args: A) =>
    account ? (appQueryClient.getQueryData<T>(keyOf(account, ...args)) ?? null) : null;

  const drop = (queryKey: QueryKey) => {
    void appQueryClient.cancelQueries({ queryKey, exact: true });
  };

  const send = async (account: string, args: A): Promise<T> => {
    const queryKey = keyOf(account, ...args);
    try {
      return await appQueryClient.query({
        queryKey,
        queryFn: async ({ signal }) => {
          const id = JSON.stringify(queryKey);
          const at = Date.now();
          sent.set(id, at);
          try {
            return await load(signal, ...args);
          } finally {
            if (sent.get(id) === at) sent.delete(id);
          }
        },
        staleTime: 0,
        // Offline, a read fails at once and is not left waiting.
        networkMode: 'always',
      });
    } catch (cause) {
      if (!(cause instanceof CancelledError)) throw cause;
      // The session it was sent in has ended, and nothing of it is shown again.
      if (cause.silent) return new Promise<never>(() => undefined);
      // Dropped for a newer read: that one's answer is this one's too.
      return send(account, args);
    }
  };

  const read = (account: Account, ...args: A) => {
    if (!account) return load(new AbortController().signal, ...args);
    const queryKey = keyOf(account, ...args);
    const since = sent.get(JSON.stringify(queryKey));
    if (since !== undefined && Date.now() - since > JOIN_READ_MS) drop(queryKey);
    return send(account, args);
  };

  return {
    last,
    age: (account, ...args) => {
      const state = account && appQueryClient.getQueryState(keyOf(account, ...args));
      return state ? Date.now() - state.dataUpdatedAt : Infinity;
    },
    keep: (account, answer, ...args) => {
      if (!account) return;
      const queryKey = keyOf(account, ...args);
      appQueryClient.setQueryData<T>(queryKey, answer);
      drop(queryKey);
    },
    read,
    reread: (account, ...args) => {
      if (account) drop(keyOf(account, ...args));
      return read(account, ...args);
    },
    preload: async (account, ...args) => {
      const kept = last(account, ...args);
      if (kept !== null || !account) return kept;
      return read(account, ...args).catch(() => null);
    },
  };
}
