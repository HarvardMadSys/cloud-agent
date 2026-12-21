'use client';

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';

/**
 * Where the page's Fork stands: nothing asked, its confirmation open, or the
 * fork being created. Only one fork is made at a time on a page.
 */
export type ForkPhase = 'idle' | 'confirming' | 'creating';

const ForkPhaseContext = createContext<ForkPhase>('idle');

/** The task page's Fork phase, for every Fork and Edit & rewind control in it. */
export const ForkPhaseProvider = ForkPhaseContext.Provider;

/** A small spinner in place of an action's icon while it runs. */
export function ForkSpinner() {
  return (
    <span
      aria-hidden="true"
      className="h-3 w-3 shrink-0 animate-spin rounded-full border-[1.5px] border-current border-t-transparent motion-reduce:animate-none"
    />
  );
}

/**
 * Fork from here, or Edit & rewind, on a message.
 *
 * While a fork is being created, the control that asked for it shows that it
 * is working, and every other one stays on screen unavailable with a tooltip
 * that says why. Unavailable is `aria-disabled`, not `disabled`: a disabled
 * button gets neither the pointer nor focus, so its tooltip could not show.
 */
export function ForkActionButton({
  label,
  icon,
  busy = false,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  /** A fork is being created: the control waits. */
  busy?: boolean;
  onClick: () => void;
}) {
  const t = useT();
  const phase = useContext(ForkPhaseContext);
  // Whether this control asked for the fork the page is confirming or making.
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (phase === 'idle') setAsked(false);
  }, [phase]);
  const pending = asked && phase === 'creating';
  const waiting = busy || phase === 'creating';
  const text = pending ? t('fork.creating') : label;
  return (
    <Tooltip content={waiting && !pending ? t('fork.wait') : text}>
      <button
        type="button"
        aria-label={text}
        aria-disabled={(waiting && !pending) || undefined}
        aria-busy={pending || undefined}
        onClick={() => {
          // The control that is working ignores a press too.
          if (waiting) return;
          setAsked(true);
          onClick();
        }}
        className="ui-focus-ring inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-gray-500 hover:bg-gray-100 hover:text-gray-700 aria-disabled:cursor-not-allowed aria-disabled:opacity-40 aria-disabled:hover:bg-transparent dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200"
      >
        {pending ? <ForkSpinner /> : icon}
        {text}
      </button>
    </Tooltip>
  );
}
