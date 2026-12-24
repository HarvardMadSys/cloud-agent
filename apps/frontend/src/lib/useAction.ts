'use client';

import { useCallback, useRef, useState } from 'react';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

export interface Action<Key extends string | number> {
  /** Whether a request is out: the key it was sent with, where it has one. */
  busy: Key | boolean;
  /** What the last one failed with, in words; null once the next is sent. */
  error: string | null;
  cause: unknown;
  /**
   * Sends one. While one is out it does nothing, so a button that is only marked as held may still
   * be pressed. True once the action has gone through.
   */
  run: (action: () => Promise<unknown>, key?: Key) => Promise<boolean>;
  /** Shows a failure from elsewhere, as a field's own request; null takes away the one shown. */
  fail: (cause: unknown) => void;
  /** Takes the error away, as when the form it is about is edited. */
  clear: () => void;
}

/** How long a page may take to be left; nothing tells the page that the browser stayed. */
const LEAVING_MS = 15_000;

/**
 * The end of an action that has sent the browser to another page: the button stays busy until this
 * one has gone. It works again if Back returns to the page as it was left, or after a while, as
 * when the owner stopped the other page from loading.
 */
export function leaving(): Promise<void> {
  return new Promise((resolve) => {
    window.addEventListener('pageshow', () => resolve(), { once: true });
    setTimeout(resolve, LEAVING_MS);
  });
}

/**
 * What a button sends: one request at a time, whether it is out, and why it failed.
 *
 * In a list, `run` takes the key of the row, and `busy === row.id` marks that row. `describe` words
 * the error as it is drawn, so that it follows the language on screen. Once the screen has gone,
 * nothing here is written; what the action itself does after its request still happens.
 */
export function useAction<Key extends string | number = never>(
  describe: (cause: unknown, key: Key | true) => string = getErrorMessage,
): Action<Key> {
  const [busy, setBusy] = useState<Key | boolean>(false);
  const [failed, setFailed] = useState<{ cause: unknown; key: Key | true } | null>(null);
  // Set at once, where `busy` waits for the next render: two presses in one tick see it.
  const out = useRef(false);
  const mounted = useMountedRef();

  const run = useCallback(
    async (action: () => Promise<unknown>, key: Key | true = true) => {
      if (out.current) return false;
      out.current = true;
      setBusy(key);
      setFailed(null);
      try {
        await action();
        return true;
      } catch (cause) {
        if (mounted.current) setFailed({ cause, key });
        return false;
      } finally {
        out.current = false;
        if (mounted.current) setBusy(false);
      }
    },
    [mounted],
  );
  const fail = useCallback(
    (cause: unknown) => setFailed(cause === null ? null : { cause, key: true }),
    [],
  );
  const clear = useCallback(() => setFailed(null), []);

  return {
    busy,
    error: failed && describe(failed.cause, failed.key),
    cause: failed?.cause,
    run,
    fail,
    clear,
  };
}
