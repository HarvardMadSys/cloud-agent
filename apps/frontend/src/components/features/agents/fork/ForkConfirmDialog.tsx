'use client';

import { useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { ForkIcon, RewindIcon } from '../conversation/messageIcons';
import { ExitGhost } from '@/lib/exitGhost';

/** What the owner asked for: a Fork, or an Edit & rewind that carries a message. */
export type ForkKind = 'fork' | 'rewind';

/**
 * The confirmation before a Fork or an Edit & rewind. It says what the new
 * task gets, and that it shares this task's files: a fork has its own agent
 * session but not its own workspace, so rewinding undoes no file change.
 */
export function ForkConfirmDialog({
  kind,
  onCancel,
  onConfirm,
}: {
  kind: ForkKind;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useModalDialog(panel, { onClose: onCancel, initialFocus: 'button[data-confirm]' });
  const rewind = kind === 'rewind';
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('fork.dialog.cancel')}
        onClick={onCancel}
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-body`}
        className="ui-dialog-panel ui-card relative max-h-full w-full max-w-md overflow-y-auto p-5"
      >
        <h2
          id={`${id}-title`}
          className="flex items-center gap-2 text-base font-semibold text-foreground"
        >
          <span className="text-muted">{rewind ? <RewindIcon /> : <ForkIcon />}</span>
          {t(rewind ? 'fork.dialog.rewindTitle' : 'fork.dialog.forkTitle')}
        </h2>
        <div id={`${id}-body`} className="mt-3 space-y-2 text-sm leading-relaxed text-secondary">
          <p>{t(rewind ? 'fork.dialog.rewindBody' : 'fork.dialog.forkBody')}</p>
          <div className="space-y-2 rounded-lg bg-amber-50 px-3 py-2 text-amber-900 ring-1 ring-inset ring-amber-600/15 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20">
            <p>{t('fork.dialog.shared')}</p>
            {rewind ? <p>{t('fork.dialog.rewindFiles')}</p> : null}
          </div>
        </div>
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button type="button" onClick={onCancel} className="ui-button ui-button-ghost min-h-10">
            {t('fork.dialog.cancel')}
          </button>
          <button
            type="button"
            data-confirm
            onClick={onConfirm}
            className="ui-button ui-button-primary min-h-10"
          >
            {t(rewind ? 'fork.dialog.confirmRewind' : 'fork.dialog.confirmFork')}
          </button>
        </div>
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}
