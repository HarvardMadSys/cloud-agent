'use client';

import '@/lib/i18n/dictionaries/conversationPage';
import { buttonClass } from '@/components/ui/Button';
import { Spinner } from '@/components/ui/Spinner';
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

/**
 * Fork from here, or Edit & rewind, on a message. Unavailable is `aria-disabled`, not `disabled`:
 * a disabled button gets neither the pointer nor focus, so its tooltip could not say why. A tap
 * opens that tooltip too, since a finger has no hover.
 */
export function ForkActionButton({
  label,
  icon,
  showLabel = false,
  busy = false,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  /** Whether the label stands beside the icon, or is only its name and tooltip. */
  showLabel?: boolean;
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
    <Tooltip content={reason ? t(reason) : text} onTouch={reason !== null}>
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
        className={`${buttonClass('quiet')} ui-button-held ${showLabel ? '' : 'ui-button-quiet-icon'}`}
      >
        {pending ? <Spinner /> : icon}
        {showLabel ? text : null}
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
