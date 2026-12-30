import { CancelledError, hashKey, type QueryKey } from '@tanstack/react-query';
import { appQueryClient } from './appQueryClient';

type Account = string | undefined;

/**
 * How long a view that opens joins a read already under way. After that it sends its own, so that
 * one stalled request does not hold up every later visit.
 */
export const JOIN_READ_MS = 10_000;

export interface KeptRead<T, A extends readonly unknown[]> {
  /** The cache key of one answer. */
  keyOf: (account: string, ...args: A) => QueryKey;
  /** The last answer, or null. It may be out of date: show it, and `read` again. */
  last: (account: Account, ...args: A) => T | null;
  /** How long ago the last answer came, in milliseconds. */
  age: (account: Account, ...args: A) => number;
  /** Takes an answer that came another way, such as a save's, ahead of a read under way. */
  keep: (account: Account, answer: T, ...args: A) => void;
  /** For a view that opens. It joins a read under way, and ends even when the view has gone. */
  read: (account: Account, ...args: A) => Promise<T>;
  /** For Retry: drops a read under way, whose readers get this one's answer. */
  retry: (account: Account, ...args: A) => Promise<T>;
  /**
   * After a change: drops a read under way, which may hold what was there before it. Its readers
   * get this one's answer. Where this one fails, the answer kept from before is not shown again.
   */
  reread: (account: Account, ...args: A) => Promise<T>;
  /** After a change whose view has gone: nothing from before it is shown again. */
  forget: (account: Account, ...args: A) => void;
  /** `forget`, for every account and all arguments: after a change that any of them may show. */
  forgetAll: () => void;
  /** Once they may no longer be read: no answer is left. A read under way ends as it would. */
  empty: () => void;
  /** Reads ahead of the view, where nothing is kept yet. A failure is left to the view. */
  preload: (account: Account, ...args: A) => Promise<T | null>;
}

/**
 * A read whose last answer its view shows at once on the next visit, while it reads again. The
 * answers are in the app's query cache, under `name` and the account they were read for, and a
 * change of session empties it. Without an account nothing is kept, and each read asks the server.
 *
 * `most` is how many answers are kept, the latest ones, where the arguments can be anything, such
 * as the words of a search. `key` is which of them tell two answers apart, where not all do: of a
 * week that ends now, the exact ends do not. `readOn` reads instead of `load` while the last answer
 * may still be shown, from that answer: for one that grows, of which only the end is new.
 */
export function keptRead<T, A extends readonly unknown[] = []>(
  name: string,
  load: (signal: AbortSignal, ...args: A) => Promise<T>,
  {
    most = Infinity,
    key = (...args) => args,
    readOn,
  }: {
    most?: number;
    key?: (...args: A) => readonly unknown[];
    readOn?: (last: T, signal: AbortSignal, ...args: A) => Promise<T>;
  } = {},
): KeptRead<T, A> {
  const keyOf = (account: string, ...args: A): QueryKey => [name, account, ...key(...args)];
  const answers = appQueryClient.getQueryCache();
  // No view watches an answer between two visits, which may be hours apart.
  appQueryClient.setQueryDefaults([name], { gcTime: Infinity });

  /** When the read under way was sent, by key. */
  const sent = new Map<string, number>();
  /** How many reads have been dropped, by key: a reader of one goes on to the next. */
  const drops = new Map<string, number>();
  /** The keys whose answer is from before a change, until the next answer. */
  const outdated = new Set<string>();

  const last = (account: Account, ...args: A) => {
    if (!account) return null;
    const queryKey = keyOf(account, ...args);
    if (outdated.has(hashKey(queryKey))) return null;
    return appQueryClient.getQueryData<T>(queryKey) ?? null;
  };

  const letOldGo = () => {
    if (most === Infinity) return;
    answers
      .findAll({ queryKey: [name], fetchStatus: 'idle' })
      .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)
      .slice(most)
      .forEach((query) => answers.remove(query));
  };

  const drop = (queryKey: QueryKey) => {
    const id = hashKey(queryKey);
    drops.set(id, (drops.get(id) ?? 0) + 1);
    void appQueryClient.cancelQueries({ queryKey, exact: true });
  };

  const send = async (account: string, args: A): Promise<T> => {
    const queryKey = keyOf(account, ...args);
    const id = hashKey(queryKey);
    const before = drops.get(id);
    try {
      const answer = await appQueryClient.query({
        queryKey,
        queryFn: async ({ signal }) => {
          const at = Date.now();
          sent.set(id, at);
          try {
            const before = readOn ? last(account, ...args) : null;
            const loaded = await (readOn && before !== null
              ? readOn(before, signal, ...args)
              : load(signal, ...args));
            if (!signal.aborted) outdated.delete(id);
            return loaded;
          } finally {
            if (sent.get(id) === at) sent.delete(id);
          }
        },
        staleTime: 0,
        // Offline, a read fails at once and is not left waiting.
        networkMode: 'always',
      });
      letOldGo();
      // A dropped read ends with the answer kept until then, where there is one.
      return drops.get(id) === before ? answer : await send(account, args);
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
    const since = sent.get(hashKey(queryKey));
    if (since !== undefined && Date.now() - since > JOIN_READ_MS) drop(queryKey);
    return send(account, args);
  };

  const retry = (account: Account, ...args: A) => {
    if (account) drop(keyOf(account, ...args));
    return read(account, ...args);
  };

  return {
    keyOf,
    last,
    age: (account, ...args) => {
      const state = account && appQueryClient.getQueryState(keyOf(account, ...args));
      return state ? Date.now() - state.dataUpdatedAt : Infinity;
    },
    keep: (account, answer, ...args) => {
      if (!account) return;
      const queryKey = keyOf(account, ...args);
      outdated.delete(hashKey(queryKey));
      appQueryClient.setQueryData<T>(queryKey, answer);
      // Its readers get the answer just kept.
      void appQueryClient.cancelQueries({ queryKey, exact: true });
      letOldGo();
    },
    read,
    retry,
    reread: async (account, ...args) => {
      try {
        return await retry(account, ...args);
      } catch (cause) {
        if (account) outdated.add(hashKey(keyOf(account, ...args)));
        throw cause;
      }
    },
    forget: (account, ...args) => {
      if (!account) return;
      const queryKey = keyOf(account, ...args);
      outdated.add(hashKey(queryKey));
      drop(queryKey);
    },
    forgetAll: () => {
      for (const { queryKey } of answers.findAll({ queryKey: [name] })) {
        outdated.add(hashKey(queryKey));
        drop(queryKey);
      }
    },
    empty: () => {
      for (const query of answers.findAll({ queryKey: [name] })) {
        // A read that is dropped goes back to the answer before it.
        outdated.add(hashKey(query.queryKey));
        query.setState({ data: undefined, dataUpdatedAt: 0 });
      }
    },
    preload: async (account, ...args) => {
      const kept = last(account, ...args);
      if (kept !== null || !account) return kept;
      return read(account, ...args).catch(() => null);
    },
  };
}
