'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useMountedRef } from '@/lib/useMountedRef';

/** How long a control says it copied. A repeat press starts this again, and nothing else. */
export const COPY_HOLD_MS = 1500;

export type CopyState = 'idle' | 'copied' | 'failed';

/**
 * Copying with its confirmation on the control pressed: `state` is `copied`
 * for `COPY_HOLD_MS`, or `failed` until the next press. `copy` answers whether
 * the text reached the clipboard. It cannot on a page served over plain HTTP,
 * or where the browser refuses.
 */
export function useCopy(): { state: CopyState; copy: (text: string) => Promise<boolean> } {
  const [state, setState] = useState<CopyState>('idle');
  const revert = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // The control may be gone by the time the clipboard answers.
  const mounted = useMountedRef();
  useEffect(() => () => clearTimeout(revert.current), []);
  const copy = useCallback(
    async (text: string) => {
      let copied = true;
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        copied = false;
      }
      if (!mounted.current) return copied;
      clearTimeout(revert.current);
      setState(copied ? 'copied' : 'failed');
      if (copied) revert.current = setTimeout(() => setState('idle'), COPY_HOLD_MS);
      return copied;
    },
    [mounted],
  );
  return { state, copy };
}

const ICON = 'col-start-1 row-start-1';
/** The icon giving way shrinks and fades as the other arrives (`ui-icon-in`). */
const GONE = 'scale-[0.8] opacity-0 transition-[opacity,transform]';

const COPY_ICON = (
  <>
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path strokeLinecap="round" d="M5 15V7a2 2 0 0 1 2-2h8" />
  </>
);

/**
 * The copy icon, which gives way to a check in the same place while `copied`.
 * `icon` is the drawing of a control that copies something of its own, as a link.
 */
export function CopyMark({
  copied,
  icon = COPY_ICON,
  size = 'h-3.5 w-3.5',
}: {
  copied: boolean;
  icon?: ReactNode;
  size?: string;
}) {
  // The copy icon the control opened with is simply there; one that comes back arrives.
  const [used, setUsed] = useState(copied);
  if (copied && !used) setUsed(true);
  return (
    <span aria-hidden="true" data-copied={copied || undefined} className="inline-grid shrink-0">
      <svg
        className={`${ICON} ${size} ${copied ? GONE : used ? 'ui-icon-in' : ''}`}
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        {icon}
      </svg>
      <svg
        className={`${ICON} ${size} text-status-success ${copied ? 'ui-icon-in' : GONE}`}
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2.25}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="m5 12.5 4.5 4.5L19 7.5" />
      </svg>
    </span>
  );
}
