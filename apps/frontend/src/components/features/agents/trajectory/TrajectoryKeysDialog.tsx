'use client';

// The Trajectory tab's keys, opened with `?` or the list's `?` button. Escape
// closes it before any layer under it, as every dialog does.

import Link from 'next/link';
import { useId, useRef } from 'react';
import { createPortal } from 'react-dom';

import { useT } from '@/components/providers';
import { KeyCaps } from '@/components/ui/KeyCaps';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';
import { TRAJECTORY_KEYS, TRAJECTORY_KEY_LABELS } from '@/lib/keyboardShortcuts';
import { ExitGhost } from '@/lib/exitGhost';

function KeysPanel({ singleKeys, onClose }: { singleKeys: boolean; onClose: () => void }) {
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
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-dialog-panel ui-card relative max-h-full w-full max-w-sm overflow-y-auto p-5"
      >
        <h2 id={titleId} className="text-base font-semibold text-foreground">
          {t('trajectory.keys.title')}
        </h2>
        {singleKeys ? (
          <p className="mt-1 text-xs leading-5 text-secondary">{t('trajectory.keys.note')}</p>
        ) : (
          <p className="mt-1 text-xs leading-5 text-foreground">
            {t('trajectory.keys.off')}{' '}
            <Link href={SETTINGS_PATHS.shortcuts} className="ui-link ui-focus-ring rounded">
              {t('trajectory.keys.turnOn')}
            </Link>
          </p>
        )}
        <dl className="mt-3 space-y-1 text-sm">
          {TRAJECTORY_KEYS.map(({ action, key }) => (
            <div key={action} className="flex items-center justify-between gap-3">
              <dt className="text-foreground">{t(TRAJECTORY_KEY_LABELS[action])}</dt>
              <dd className="shrink-0">
                <KeyCaps keys={key} />
              </dd>
            </div>
          ))}
          <div className="flex items-center justify-between gap-3">
            <dt className="text-foreground">{t('trajectory.keys.escape')}</dt>
            <dd className="shrink-0">
              <KeyCaps keys="Esc" />
            </dd>
          </div>
        </dl>
        <div className="mt-4 flex justify-end">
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
      <ExitGhost />
    </div>,
    document.body,
  );
}

export function TrajectoryKeysDialog({
  open,
  singleKeys,
  onClose,
}: {
  open: boolean;
  /** The account has keys pressed alone on; the list says when they are off. */
  singleKeys: boolean;
  onClose: () => void;
}) {
  return open ? <KeysPanel singleKeys={singleKeys} onClose={onClose} /> : null;
}
