'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers';

/**
 * Restore for an older version, and the confirmation that takes its place.
 * One replaces the other, so focus goes along: into the confirmation when
 * Restore is pressed, and back to Restore when it is cancelled.
 */
export function RestoreVersion({
  confirming,
  busy,
  next,
  onConfirming,
  onRestore,
}: {
  confirming: boolean;
  busy: boolean;
  /** The version a restore saves. */
  next: number;
  onConfirming: (confirming: boolean) => void;
  onRestore: () => void;
}) {
  const t = useT();
  const group = useRef<HTMLDivElement>(null);
  const restore = useRef<HTMLButtonElement>(null);
  // Only a press here moves focus: opening the History tab, or another
  // version's confirmation closing this one, leaves it where it is.
  const pressed = useRef(false);
  useLayoutEffect(() => {
    if (!pressed.current) return;
    pressed.current = false;
    (confirming ? group.current?.querySelector('button') : restore.current)?.focus();
  }, [confirming]);
  const swap = (open: boolean) => {
    pressed.current = true;
    onConfirming(open);
  };
  return confirming ? (
    <div ref={group} className="space-y-2 rounded-md bg-surface-muted p-2">
      <p className="text-xs">{t('environment.restoreConfirm', { revision: next })}</p>
      <div className="flex gap-2">
        <button
          type="button"
          className="ui-button ui-button-primary ui-button-held"
          aria-disabled={busy}
          onClick={onRestore}
        >
          {t('environment.confirmRestore')}
        </button>
        <button type="button" className="ui-button ui-button-ghost" onClick={() => swap(false)}>
          {t('environment.cancel')}
        </button>
      </div>
    </div>
  ) : (
    <button
      ref={restore}
      type="button"
      className="ui-button ui-button-secondary"
      onClick={() => swap(true)}
    >
      {t('environment.restore')}
    </button>
  );
}
