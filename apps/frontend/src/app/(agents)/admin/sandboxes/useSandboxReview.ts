import { useCallback, useEffect, useRef, useState } from 'react';

import { getAdminSandbox } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';
import { applySandboxAction, type SandboxAction } from './sandboxActions';
import {
  appliedResult,
  blockedReason,
  stateWhenRead,
  type ReviewedSandbox,
  type SandboxResult,
  type SandboxTarget,
} from './sandboxReview';

const CONCURRENCY = 4;

async function runBounded<T>(items: T[], signal: AbortSignal, apply: (item: T) => Promise<void>) {
  let index = 0;
  await Promise.all(
    Array.from({ length: Math.min(CONCURRENCY, items.length) }, async () => {
      while (!signal.aborted && index < items.length) {
        const item = items[index++];
        await apply(item);
      }
    }),
  );
}

async function readTarget({ id, title }: SandboxTarget, signal: AbortSignal) {
  const item: ReviewedSandbox = { id, title, detail: null, observedAtMs: 0, error: null };
  try {
    const detail = await getAdminSandbox(id, signal);
    if (detail.sandbox.id !== id) throw new Error('Another sandbox was answered. Check again.');
    return { ...item, detail, observedAtMs: performance.now() };
  } catch (cause) {
    if (accessDenied(cause)) throw cause;
    return { ...item, error: getErrorMessage(cause) };
  }
}

/**
 * Reads each sandbox once for the question about it, and sends the change for exactly what was
 * read. Nothing is read again by itself: a change refused, or a review too old, is reviewed again
 * by the administrator (`again`). Leaving ends the requests that are out and sends no more.
 */
export function useSandboxReview(
  kind: SandboxAction,
  targets: SandboxTarget[],
  onDenied: () => void,
  resume = false,
) {
  const [review, setReview] = useState<ReviewedSandbox[] | null>(null);
  const [results, setResults] = useState<SandboxResult[] | null>(null);
  const [applying, setApplying] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const sending = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const read = new Map<string, ReviewedSandbox>();
    runBounded(targets, signal, async (target) => {
      read.set(target.id, await readTarget(target, signal));
    }).then(
      () => {
        if (!signal.aborted) setReview(targets.map(({ id }) => read.get(id)!));
      },
      () => {
        if (signal.aborted) return;
        controller.abort();
        onDenied();
      },
    );
    return () => controller.abort();
  }, [targets, attempt, onDenied]);
  useEffect(() => () => sending.current?.abort(), []);

  const again = useCallback(() => {
    setReview(null);
    setResults(null);
    setAttempt((value) => value + 1);
  }, []);

  /** Sends the change for `eligible`, as reviewed. Null when the page has been left. */
  async function apply(eligible: ReviewedSandbox[]): Promise<SandboxResult[] | null> {
    if (sending.current || !review) return null;
    const controller = new AbortController();
    const { signal } = controller;
    sending.current = controller;
    const now = performance.now();
    let latest = review.map(({ id, title, ...item }): SandboxResult => {
      const chosen = eligible.some((one) => one.id === id);
      if (chosen) return { id, title, status: 'queued', message: 'Waiting to be sent.' };
      const message = blockedReason({ id, title, ...item }, kind, now, resume) ?? 'Left alone.';
      return { id, title, status: 'skipped', message };
    });
    const report = (id: string, result: Pick<SandboxResult, 'status' | 'message'>) => {
      latest = latest.map((item) => (item.id === id ? { ...item, ...result } : item));
      setResults(latest);
    };
    setApplying(true);
    setResults(latest);
    try {
      await runBounded(eligible, signal, async (item) => {
        // The requests before it may have taken long. A newer identity is never fetched and sent
        // in the place of the one that was confirmed.
        const blocked = blockedReason(item, kind, performance.now(), resume);
        if (blocked || !item.detail) {
          report(item.id, { status: 'skipped', message: blocked ?? 'It was not read.' });
          return;
        }
        try {
          const next = await applySandboxAction(
            kind,
            item.detail.sandbox,
            signal,
            stateWhenRead(item).staleInventoryEntry,
          );
          if (!signal.aborted) report(item.id, appliedResult(kind, next));
        } catch (cause) {
          if (signal.aborted) return;
          if (accessDenied(cause)) {
            controller.abort();
            onDenied();
          } else report(item.id, { status: 'failed', message: getErrorMessage(cause) });
        }
      });
      return signal.aborted ? null : latest;
    } finally {
      sending.current = null;
      if (!signal.aborted) setApplying(false);
    }
  }

  return { review, results, applying, again, apply };
}
