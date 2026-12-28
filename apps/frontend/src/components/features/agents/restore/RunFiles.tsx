'use client';

import type { ComponentProps } from 'react';

import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import { onDemand } from '@/lib/onDemand';
import { TURN_ACTION } from '../conversation/turnAction';
import { isActiveJobState } from '../conversationJob';
import { useRestores } from './FileRestoresProvider';
import { RestoreIcon } from './RestoreIcon';

/**
 * Restore files, in the row a run ends with. It is there for every run that has ended since the
 * service saves files, and says why where it cannot be pressed (`ForkActionButton`).
 */
export function RestoreFilesAction({ jobId }: { jobId: string }) {
  const t = useT();
  const restores = useRestores();
  const run = restores?.runs.get(jobId);
  if (!restores || !run || isActiveJobState(run.state)) return null;
  const reason: TranslationKey | null = run.files_saved
    ? restores.blocked
    : `restore.notSaved.${run.files_not_saved ?? 'failed'}`;
  return (
    <Tooltip content={t(reason ?? 'restore.tip')} onTouch={reason !== null}>
      <button
        type="button"
        aria-disabled={reason ? true : undefined}
        onClick={() => {
          if (!reason)
            restores.ask({
              kind: 'restore',
              id: crypto.randomUUID(),
              jobId,
              turn: run.turn_no ?? 1,
            });
        }}
        className={`${TURN_ACTION} ui-button-held`}
      >
        <RestoreIcon />
        {t('restore.action')}
      </button>
    </Tooltip>
  );
}

type LineProps = ComponentProps<typeof import('./RestoredLine').RestoredLine>;

const RestoredLine = onDemand<LineProps>(
  () => import('./RestoredLine').then((module) => module.RestoredLine),
  (_, waiting) => (waiting.failed ? <PartWaiting {...waiting} /> : null),
);

/** What was done to the files after the run ended and before the next one began. */
export function RestoredLines({ jobId }: { jobId: string }) {
  const page = useRestores();
  const lines = page?.after.get(jobId);
  if (!page || !lines) return null;
  return lines.map((restore) => <RestoredLine key={restore.id} restore={restore} page={page} />);
}
