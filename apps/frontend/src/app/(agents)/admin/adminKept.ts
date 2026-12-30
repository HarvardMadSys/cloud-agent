'use client';

import { useEffect, useMemo, useRef } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { ADMIN_REQUEST_EVENT, type AdminRequest } from '@/lib/api/client';
import { pause } from '@/lib/api/reconnect';
import { keptRead, type KeptRead } from '@/lib/query/keptRead';

// The last answers of the admin pages. A page shows them at once and reads again behind them
// (`reads/`), so moving between the pages waits for the server at most once.
//
// Any change of the deployment may show on several pages: suspending an account is in People, in
// the Overview and in the audit log. So each one, whichever page sends it, makes every kept answer
// outdated, and no read is sent while it is under way. A refused request empties them all.

/** How long the server is given to finish a change whose answer will not come. */
export const ADMIN_UNANSWERED_CHANGE_MS = 5_000;

/** How many selections of one page are kept, such as searches of People. */
const SELECTIONS_KEPT = 20;

const reads = new Set<{ forgetAll: () => void; empty: () => void }>();
const listeners = new Set<() => void>();
/** The changes sent and not answered yet. */
const changes = new Set<Promise<void>>();
/** The changes whose answer was lost, for as long as the server may still be making them. */
let lost = 0;
/** Whether what is read now may be from before a change. */
const unsettled = () => changes.size > 0 || lost > 0;
let refusals = 0;
/** How often a request has been refused. */
export const adminRefusals = () => refusals;

/** How often the kept answers have been made outdated or emptied. */
let forgotten = 0;

/** Once the account may no longer administer the deployment. */
export function emptyAdminAnswers() {
  refusals += 1;
  forgotten += 1;
  reads.forEach((read) => read.empty());
}

/**
 * Differs from an earlier call's answer once a change has made kept answers outdated, or a refusal
 * has emptied them: what was asked for before that is not to be kept.
 */
export const adminChangesSeen = () => forgotten;

function forgetAnswers() {
  forgotten += 1;
  reads.forEach((read) => read.forgetAll());
  listeners.forEach((listener) => listener());
}

/** Calls `listener` each time a change has made the kept answers outdated. */
export function onAdminChanged(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function follow({ answer, changes: isChange }: AdminRequest) {
  answer.then(
    ({ status }) => {
      if (status === 401 || status === 403) emptyAdminAnswers();
    },
    () => undefined,
  );
  if (!isChange) return;
  const over = () => {
    changes.delete(change);
    forgetAnswers();
  };
  const change = answer.then(over, () => {
    // Aborted or lost, it may still be at work on the server.
    lost += 1;
    over();
    setTimeout(() => {
      lost -= 1;
      forgetAnswers();
    }, ADMIN_UNANSWERED_CHANGE_MS);
  });
  changes.add(change);
}
if (typeof window !== 'undefined') {
  window.addEventListener(ADMIN_REQUEST_EVENT, (event) =>
    follow((event as CustomEvent<AdminRequest>).detail),
  );
}

/**
 * Calls `again` as each change ends that was under way, or lost, when the view opened. A read waits
 * for one only so long, so the view may show the state from before it. A change that the view sends
 * itself is the view's to follow.
 */
export function useAgainAfterChange(again: () => void, enabled = true): void {
  const latest = useRef(again);
  useEffect(() => {
    latest.current = again;
  });
  useEffect(() => {
    if (!enabled || !unsettled()) return undefined;
    const stop = onAdminChanged(() => {
      if (!unsettled()) stop();
      latest.current();
    });
    return stop;
  }, [enabled]);
}

/** The pages of a list that were on screen when it was left, and how many came after the first. */
export interface LeftPages<T> {
  page: T;
  later: number;
}

interface AdminKept<T, A extends readonly unknown[]> extends KeptRead<T, A> {
  /** For a list with more than one page, whose first page alone is the kept answer. */
  left: Pick<KeptRead<LeftPages<T>, A>, 'last' | 'keep' | 'forget'>;
}

/** `keptRead` for what only administrators may read. `readOn` is that of `keptRead`. */
export function adminKept<T, A extends readonly unknown[] = []>(
  name: string,
  load: (signal: AbortSignal, ...args: A) => Promise<T>,
  key?: (...args: A) => readonly unknown[],
  readOn?: (last: T, signal: AbortSignal, ...args: A) => Promise<T>,
): AdminKept<T, A> {
  const attempt = async (signal: AbortSignal, send: () => Promise<T>): Promise<T> => {
    // The answer to a read sent now could be from before the change.
    if (changes.size) {
      await Promise.race([Promise.all(changes), pause(ADMIN_UNANSWERED_CHANGE_MS, signal)]);
      signal.throwIfAborted();
    }
    const before = refusals;
    const answer = await send();
    // Another request was refused meanwhile: this answer is kept only if it is still allowed.
    return refusals === before ? answer : attempt(signal, send);
  };
  const read = keptRead<T, A>(
    `admin-${name}`,
    (signal, ...args) => attempt(signal, () => load(signal, ...args)),
    {
      most: SELECTIONS_KEPT,
      key,
      readOn:
        readOn && ((last, signal, ...args) => attempt(signal, () => readOn(last, signal, ...args))),
    },
  );
  const left = keptRead<LeftPages<T>, A>(
    `admin-${name}-left`,
    () => Promise.reject(new Error('Only a list that is left keeps its pages')),
    { most: SELECTIONS_KEPT, key },
  );
  reads.add(read);
  reads.add(left);
  return {
    ...read,
    last: (account, ...args) => (changes.size ? null : read.last(account, ...args)),
    left: {
      ...left,
      last: (account, ...args) => (changes.size ? null : left.last(account, ...args)),
    },
  };
}

/** A kept read of one account and one selection, as `useAdminRead` and `useCursorPages` take it. */
export interface AdminView<T> {
  last: () => T | null;
  read: () => Promise<T>;
  reread: () => Promise<T>;
  keep: (answer: T) => void;
  /** The pages of a list as they were left, for `useCursorPages`. */
  left?: {
    last: () => LeftPages<T> | null;
    keep: (pages: LeftPages<T>) => void;
    forget: () => void;
  };
}

/** The same view until the account or the selection changes, which is told by its JSON. */
export function useAdminView<T, A extends readonly unknown[]>(
  kept: KeptRead<T, A> & Partial<Pick<AdminKept<T, A>, 'left'>>,
  ...selection: A
): AdminView<T> {
  const account = useSignedInAccount();
  const key = JSON.stringify(selection);
  return useMemo(() => {
    const args = JSON.parse(key) as A;
    const { left } = kept;
    return {
      last: () => kept.last(account, ...args),
      read: () => kept.read(account, ...args),
      reread: () => kept.reread(account, ...args),
      keep: (answer) => kept.keep(account, answer, ...args),
      left: left && {
        last: () => left.last(account, ...args),
        keep: (pages) => left.keep(account, pages, ...args),
        forget: () => left.forget(account, ...args),
      },
    };
  }, [account, kept, key]);
}

/** Two views read as one. */
export function useBothViews<T, U>(one: AdminView<T>, two: AdminView<U>): AdminView<[T, U]> {
  return useMemo(
    () => ({
      last: () => {
        const [first, second] = [one.last(), two.last()];
        return first === null || second === null ? null : [first, second];
      },
      read: () => Promise.all([one.read(), two.read()]),
      reread: () => Promise.all([one.reread(), two.reread()]),
      keep: ([first, second]) => {
        one.keep(first);
        two.keep(second);
      },
    }),
    [one, two],
  );
}
