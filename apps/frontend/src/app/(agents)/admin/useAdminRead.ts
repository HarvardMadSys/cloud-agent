'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange, type AdminView } from './adminKept';
import { accessDenied, notFound } from './shared';
import { useFailure } from './useFailure';

/** One read behind a part of a page: what it holds, and why it holds nothing newer. */
export interface PartRead<T> {
  data: T | null;
  error: string | null;
}

/** What a read answered, and which view and request it answers. */
interface Answer<T> {
  view: AdminView<T>;
  /** Null while the answer is one from before, which is shown and read again. */
  nonce: number | null;
  data: T | null;
  error: string | null;
  gone?: boolean;
}

function keptAnswer<T>(view: AdminView<T>): Answer<T> | null {
  const data = view.last();
  return data === null ? null : { view, nonce: null, data, error: null };
}

/**
 * One admin read. It starts from the answer kept for its `view`, if there is one, and reads again.
 * `refreshKey` is what Refresh changes. A failed read keeps the previous answer; a new `view`, or a
 * refused session, drops it, so one selection's records never sit under another's. That holds from
 * the render that brings the new `view`: an effect would drop the old answer only after it had been
 * drawn once more.
 */
export function useAdminRead<T>(
  view: AdminView<T>,
  refreshKey: number,
  onDenied: (cause: unknown) => void,
  enabled = true,
): {
  data: T | null;
  error: string | null;
  /** Also while an answer from before is shown. */
  loading: boolean;
  stale: boolean;
  /** Whether the server said that there is no such thing, until it answers with it. */
  gone: boolean;
  /** Whether there is an answer, kept or new, or a failure, which a Refresh does not undo. */
  answered: boolean;
  /** Reads again, as a Refresh of this read alone. */
  retry: () => void;
  /** Takes an answer that came another way, such as a change's. */
  replace: (data: T) => void;
} {
  const [retries, setRetries] = useState(0);
  const nonce = refreshKey + retries;
  const [answer, setAnswer] = useState(() => keptAnswer(view));
  const [asked, setAsked] = useState({ view, enabled });
  /** The last read sent: another `nonce` of the same view is a Refresh. */
  const sent = useRef<{ view: AdminView<T>; nonce: number } | null>(null);
  const [changes, setChanges] = useState(0);
  useAgainAfterChange(() => setChanges((value) => value + 1), enabled);
  if (asked.view !== view || asked.enabled !== enabled) {
    setAsked({ view, enabled });
    if (asked.view !== view) setAnswer(keptAnswer(view));
    // What it asked for last may have been answered after it was left.
    else if (enabled) setAnswer((last) => keptAnswer(view) ?? (last && { ...last, nonce: null }));
  }

  useEffect(() => {
    if (!enabled) return undefined;
    let left = false;
    const again = sent.current?.view === view && sent.current.nonce !== nonce;
    sent.current = { view, nonce };
    (again ? view.reread() : view.read()).then(
      (data) => {
        if (!left) setAnswer({ view, nonce, data, error: null });
      },
      (e: unknown) => {
        if (left) return;
        if (accessDenied(e)) {
          setAnswer({ view, nonce, data: null, error: null });
          onDenied(e);
          return;
        }
        const error = getErrorMessage(e);
        setAnswer((last) => {
          const before = last?.view === view ? last : null;
          const gone = notFound(e) || before?.gone;
          return { view, nonce, data: before?.data ?? null, error, gone };
        });
      },
    );
    return () => {
      left = true;
    };
  }, [view, nonce, changes, onDenied, enabled]);

  const retry = useCallback(() => setRetries((value) => value + 1), []);
  const replace = useCallback(
    (data: T) => {
      view.keep(data);
      setAnswer({ view, nonce, data, error: null });
    },
    [view, nonce],
  );

  const own = answer?.view === view ? answer : null;
  const loading = enabled && own?.nonce !== nonce;
  const data = own?.data ?? null;
  const error = loading ? null : (own?.error ?? null);
  const stale = error !== null && data !== null;
  const gone = own?.gone ?? false;
  return { data, error, loading, stale, gone, answered: own !== null, retry, replace };
}

/** `useAdminRead` for one part of a page, which says that it has no reading until it has one. */
export function usePartRead<T>(...asked: Parameters<typeof useAdminRead<T>>) {
  const read = useAdminRead(...asked);
  return { ...read, error: useFailure(read.error, read.loading) };
}
