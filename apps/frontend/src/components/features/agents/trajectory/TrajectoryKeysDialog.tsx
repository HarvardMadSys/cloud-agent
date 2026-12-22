'use client';

// The Trajectory tab's keys, opened with `?` or the list's `?` button.

import Link from 'next/link';

import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { KeyCaps } from '@/components/ui/KeyCaps';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';
import { TRAJECTORY_KEYS } from '@/lib/keyboardShortcuts';

function KeysPanel({ singleKeys, onClose }: { singleKeys: boolean; onClose: () => void }) {
  const t = useT();
  return (
    <DialogFrame
      size="sm"
      title={t('trajectory.keys.title')}
      description={
        singleKeys ? (
          t('trajectory.keys.note')
        ) : (
          <span className="text-foreground">
            {t('trajectory.keys.off')}{' '}
            <Link href={SETTINGS_PATHS.shortcuts} className="ui-link ui-focus-ring rounded">
              {t('trajectory.keys.turnOn')}
            </Link>
          </span>
        )
      }
      closeLabel={t('trajectory.keys.close')}
      onClose={onClose}
    >
      <dl className="space-y-1 text-sm">
        {TRAJECTORY_KEYS.map(({ action, key }) => (
          <div key={action} className="flex items-center justify-between gap-3">
            <dt className="text-foreground">{t(`trajectory.keys.${action}`)}</dt>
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
    </DialogFrame>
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
