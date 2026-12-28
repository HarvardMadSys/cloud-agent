'use client';

import { useId, useState } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import '@/lib/i18n/dictionaries/restoreDialog';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkConfirmDialog } from '../fork/ForkConfirmDialog';
import { RestorePreview } from './RestorePreview';
import { useRestore } from './useRestore';

/**
 * Edit & rewind, with the choice to restore the files too. They are restored first: if that fails,
 * no fork is made, and one made after it starts from the files its agent remembers.
 */
export function RewindDialog({
  run,
  blocked,
  onCancel,
  onConfirm,
  onSettled,
}: {
  /** The first run that is left out of the fork. */
  run: AgentJobApi;
  /** Why no files can be restored now. */
  blocked: TranslationKey | null;
  onCancel: () => void;
  onConfirm: () => void;
  onSettled: () => void;
}) {
  const t = useT();
  const reasonId = useId();
  const [chosen, setChosen] = useState(false);
  const [request] = useState(() => ({
    kind: 'restore' as const,
    id: crypto.randomUUID(),
    jobId: run.id,
    turn: run.turn_no ?? 1,
  }));
  const restore = useRestore({
    request,
    idle: !chosen || blocked !== null,
    whole: true,
    onDone: onConfirm,
    onSettled,
  });
  const { nothing, busy } = restore;
  const restores = chosen && !nothing;
  const reason: TranslationKey | null = run.files_saved
    ? null
    : `restore.notSaved.${run.files_not_saved ?? 'failed'}`;
  return (
    <ForkConfirmDialog
      kind="rewind"
      confirmLabel={restores ? t(busy ? 'restore.restoring' : 'restore.confirmRewind') : undefined}
      waiting={chosen && restore.changes === null}
      busy={busy}
      error={chosen ? restore.error : undefined}
      onCancel={onCancel}
      onConfirm={restores ? restore.confirm : onConfirm}
      files={
        <>
          <div>
            <label
              className={`flex items-start gap-2 ${reason ? 'text-muted' : 'text-foreground'}`}
            >
              <input
                type="checkbox"
                className="mt-1 h-4 w-4 shrink-0"
                checked={chosen}
                disabled={reason !== null}
                aria-describedby={reason ? reasonId : undefined}
                onChange={(event) => {
                  if (busy) return;
                  restore.renew();
                  setChosen(event.target.checked);
                }}
              />
              {t('restore.withRewind', { turn: request.turn })}
            </label>
            {reason ? (
              <p id={reasonId} className="pl-6 text-xs">
                {t(reason)}
              </p>
            ) : null}
          </div>
          {chosen ? (
            <RestorePreview restore={restore} scope="restore.scope" blocked={blocked} />
          ) : null}
        </>
      }
    />
  );
}
