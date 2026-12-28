'use client';

import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import '@/lib/i18n/dictionaries/restoreDialog';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { RestoreRequest } from './restoredFiles';
import { RestoreIcon } from './RestoreIcon';
import { RestorePreview } from './RestorePreview';
import { useRestore } from './useRestore';

const WORDS = {
  restore: { title: 'restore.title', scope: 'restore.scope', yes: 'restore.confirm' },
  undo: { title: 'restore.undoTitle', scope: 'restore.undoScope', yes: 'restore.putBack' },
  again: { title: 'restore.againTitle', scope: 'restore.againScope', yes: 'restore.again' },
} as const;

/** Shows what a restore would do to the files, and does it on a yes. */
export function RestoreFilesDialog({
  request,
  blocked,
  onClose,
  onDone,
  onSettled,
}: {
  request: RestoreRequest;
  /** Why no files can be restored now. A run may start while the dialog is open. */
  blocked: TranslationKey | null;
  onClose: () => void;
  onDone: () => void;
  onSettled: () => void;
}) {
  const t = useT();
  const restore = useRestore({ request, idle: blocked !== null, onDone, onSettled });
  const { nothing, busy } = restore;
  const words = WORDS[request.kind];
  return (
    <ConfirmDialog
      title={t(words.title, { turn: request.turn })}
      icon={<RestoreIcon />}
      cancelLabel={t(nothing ? 'restore.close' : 'restore.cancel')}
      confirmLabel={nothing ? undefined : t(busy ? 'restore.restoring' : words.yes)}
      waiting={restore.changes === null}
      busy={busy}
      error={restore.error}
      onCancel={onClose}
      onConfirm={restore.confirm}
    >
      <RestorePreview restore={restore} scope={words.scope} blocked={blocked} />
    </ConfirmDialog>
  );
}
