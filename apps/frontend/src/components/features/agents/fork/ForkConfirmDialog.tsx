'use client';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Callout } from '@/components/ui/Callout';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ForkIcon, RewindIcon } from '../conversation/messageIcons';
import type { CopiedFiles, ForkKind } from './forkKinds';

const WORDS = {
  fork: {
    title: 'fork.dialog.forkTitle',
    body: 'fork.dialog.forkBody',
    yes: 'fork.dialog.confirmFork',
  },
  rewind: {
    title: 'fork.dialog.rewindTitle',
    body: 'fork.dialog.rewindBody',
    yes: 'fork.dialog.confirmRewind',
  },
  join: {
    title: 'fork.dialog.joinTitle',
    body: 'fork.dialog.joinBody',
    yes: 'fork.dialog.confirmJoin',
  },
} as const;

/** Asks before a new task is made of this one, and says which files it gets. */
export function ForkConfirmDialog({
  kind,
  files,
  onCancel,
  onConfirm,
}: {
  kind: ForkKind;
  files: CopiedFiles;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const t = useT();
  const words = WORDS[kind];
  return (
    <ConfirmDialog
      title={t(words.title)}
      icon={kind === 'rewind' ? <RewindIcon /> : <ForkIcon />}
      cancelLabel={t('fork.dialog.cancel')}
      confirmLabel={t(words.yes)}
      initialFocus="confirm"
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <p>{t(words.body)}</p>
      {kind === 'join' ? (
        <Callout>
          <p>{t('fork.dialog.shared')}</p>
        </Callout>
      ) : (
        <>
          <p>
            {t(files === 'then' ? 'fork.dialog.ownFilesThen' : 'fork.dialog.ownFiles')}{' '}
            <About name={t('fork.dialog.aboutName')}>
              <p>{t('fork.dialog.aboutCopied')}</p>
              <p>{t('fork.dialog.aboutLeft')}</p>
            </About>
          </p>
          {files === 'unsaved' ? (
            <Callout>
              <p>{t('fork.dialog.filesUnsaved')}</p>
            </Callout>
          ) : null}
        </>
      )}
    </ConfirmDialog>
  );
}
