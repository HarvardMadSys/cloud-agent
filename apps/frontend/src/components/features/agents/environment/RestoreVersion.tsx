'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';

/** Restore for an older version, and the confirmation that takes its place and its focus. */
export function RestoreVersion({
  confirming,
  busy,
  held,
  next,
  onConfirming,
  onRestore,
}: {
  confirming: boolean;
  /** The restore is on its way. */
  busy: boolean;
  /** Any request of the dialog is. */
  held: boolean;
  /** The version a restore saves. */
  next: number;
  onConfirming: (confirming: boolean) => void;
  onRestore: () => void;
}) {
  const t = useT();
  const group = useRef<HTMLDivElement>(null);
  const restore = useRef<HTMLButtonElement>(null);
  // Opening the History tab, or another version's confirmation closing this one, leaves focus where
  // it is.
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
        <Button look="primary" busy={busy} held={held} onClick={() => onRestore()}>
          {t('environment.confirmRestore')}
        </Button>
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
