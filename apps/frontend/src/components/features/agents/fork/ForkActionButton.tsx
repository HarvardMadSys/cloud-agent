'use client';

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';

/** Only one fork is made at a time on a page. */
export type ForkPhase = 'idle' | 'confirming' | 'creating';

const ForkPhaseContext = createContext<ForkPhase>('idle');

export const ForkPhaseProvider = ForkPhaseContext.Provider;

const ForkBlockedContext = createContext<TranslationKey | null>(null);

/** Why no message control on the page can fork now, or null (`messageForkBlocked`). */
export const ForkBlockedProvider = ForkBlockedContext.Provider;

export function ForkSpinner() {
  return (
    <span
      aria-hidden="true"
      className="h-3 w-3 shrink-0 animate-spin rounded-full border-[1.5px] border-current border-t-transparent motion-reduce:animate-none"
    />
  );
}

/**
 * Fork from here, or Edit & rewind, on a message. Unavailable is `aria-disabled`, not `disabled`:
 * a disabled button gets neither the pointer nor focus, so its tooltip could not say why.
 */
export function ForkActionButton({
  label,
  icon,
  busy = false,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  busy?: boolean;
  onClick: () => void;
}) {
  const t = useT();
  const phase = useContext(ForkPhaseContext);
  const blocked = useContext(ForkBlockedContext);
  // Whether this control asked for the fork the page is confirming or making.
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (phase === 'idle') setAsked(false);
  }, [phase]);
  const pending = asked && phase === 'creating';
  const waiting = busy || phase === 'creating';
  const text = pending ? t('fork.creating') : label;
  const reason = unavailableReason(pending, waiting, blocked);
  return (
    <Tooltip content={reason ? t(reason) : text}>
      <button
        type="button"
        aria-label={text}
        aria-disabled={reason ? true : undefined}
        aria-busy={pending || undefined}
        onClick={() => {
          if (waiting || reason) return;
          setAsked(true);
          onClick();
        }}
        className="ui-focus-ring inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-secondary hover:bg-gray-100 hover:text-foreground aria-disabled:cursor-not-allowed aria-disabled:opacity-40 aria-disabled:hover:bg-transparent dark:hover:bg-white/10"
      >
        {pending ? <ForkSpinner /> : icon}
        {text}
      </button>
    </Tooltip>
  );
}

function unavailableReason(
  pending: boolean,
  waiting: boolean,
  blocked: TranslationKey | null,
): TranslationKey | null {
  if (pending) return null;
  if (waiting) return 'fork.wait';
  return blocked;
}
