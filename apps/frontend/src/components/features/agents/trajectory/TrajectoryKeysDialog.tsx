'use client';

// The Trajectory tab's keys, opened with `?` or the list's `?` button. Escape
// closes it before any layer under it, as every dialog does.

import { useId, useRef } from 'react';
import { createPortal } from 'react-dom';

import { useT } from '@/components/providers';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { TRAJECTORY_KEYS, TRAJECTORY_KEY_LABELS } from '@/lib/keyboardShortcuts';

function KeysPanel({ onClose }: { onClose: () => void }) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useModalDialog(panel, { onClose, initialFocus: 'button[data-close]' });
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('trajectory.keys.close')}
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-card relative max-h-full w-full max-w-sm overflow-y-auto p-5"
      >
        <h2 id={titleId} className="text-base font-semibold text-foreground">
          {t('trajectory.keys.title')}
        </h2>
        <p className="mt-1 text-xs leading-5 text-muted">{t('trajectory.keys.note')}</p>
        <dl className="mt-4 space-y-2 text-sm">
          {TRAJECTORY_KEYS.map(({ action, key }) => (
            <div key={action} className="flex items-center justify-between gap-3">
              <dt className="text-foreground">{t(TRAJECTORY_KEY_LABELS[action])}</dt>
              <dd className="shrink-0 rounded border border-border bg-surface-muted px-1.5 py-0.5 text-foreground">
                <kbd className="font-mono text-xs">{key}</kbd>
              </dd>
            </div>
          ))}
          <div className="flex items-center justify-between gap-3">
            <dt className="text-foreground">{t('trajectory.keys.escape')}</dt>
            <dd className="shrink-0 rounded border border-border bg-surface-muted px-1.5 py-0.5 text-foreground">
              <kbd className="font-mono text-xs">Esc</kbd>
            </dd>
          </div>
        </dl>
        <div className="mt-5 flex justify-end">
          <button
            type="button"
            data-close
            onClick={onClose}
            className="ui-button ui-button-primary min-h-11"
          >
            {t('trajectory.keys.close')}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

export function TrajectoryKeysDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return open ? <KeysPanel onClose={onClose} /> : null;
}
