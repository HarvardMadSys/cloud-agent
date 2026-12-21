'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { StatusLine } from '@/components/ui/ErrorText';
import { say, type Message } from '@/lib/i18n/translate';

/**
 * The environment dialog's last row: the status line with Save & test and
 * Save, or the question whether to discard unsaved changes. Both rows stay in
 * this one component, so React reuses one row's elements for the other's and
 * a button keeps focus when the row changes: Escape on Save leaves it on
 * Discard.
 */
export function EnvironmentDialogFooter({
  confirmingClose,
  setConfirmingClose,
  onClose,
  error,
  dirty,
  saved,
  global,
  isNew,
  readOnly,
  busy,
  testing,
  testButton,
  saveAndTest,
  save,
  perform,
}: {
  /** Whether closing waits for the answer to whether to discard unsaved changes. */
  confirmingClose: boolean;
  setConfirmingClose: (confirming: boolean) => void;
  onClose: () => void;
  error: Message | null;
  /** Whether the dialog holds changes not yet saved. */
  dirty: boolean;
  /** Whether the last request was a save that went through. */
  saved: boolean;
  /** Whether these are the owner's global variables. */
  global: boolean;
  /** Whether the environment is still to be saved for the first time. */
  isNew: boolean;
  readOnly: boolean;
  busy: boolean;
  /** Whether a test is still running. */
  testing: boolean;
  testButton: RefObject<HTMLButtonElement>;
  saveAndTest: () => Promise<void>;
  save: () => Promise<unknown>;
  perform: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const t = useT();
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-border px-6 py-3">
      {confirmingClose ? (
        <>
          <p className="mr-auto text-sm text-foreground">{t('environment.discardConfirm')}</p>
          <button
            type="button"
            className="ui-button ui-button-secondary"
            onClick={() => setConfirmingClose(false)}
          >
            {t('environment.keepEditing')}
          </button>
          <button type="button" className="ui-button ui-button-primary" onClick={onClose}>
            {t('environment.discard')}
          </button>
        </>
      ) : (
        <>
          <StatusLine
            error={Boolean(error)}
            className="mr-auto min-w-0 whitespace-pre-wrap text-sm"
          >
            {error
              ? say(t, error)
              : dirty
                ? t('environment.unsaved')
                : saved
                  ? t(global ? 'environment.savedGlobal' : 'environment.savedForNew')
                  : ''}
          </StatusLine>
          {global ? null : (
            <button
              ref={testButton}
              type="button"
              aria-disabled={busy || testing}
              className="ui-button ui-button-secondary ui-button-held"
              onClick={() => !testing && void saveAndTest()}
            >
              {t(dirty || isNew ? 'environment.saveAndTest' : 'environment.runTest')}
            </button>
          )}
          {/* Marked, not disabled, with nothing to save: it keeps focus once saved. */}
          {readOnly ? null : (
            <button
              type="button"
              aria-disabled={busy || (!dirty && !isNew)}
              className="ui-button ui-button-primary ui-button-held"
              onClick={() => (dirty || isNew) && void perform(save)}
            >
              {t('environment.save')}
            </button>
          )}
        </>
      )}
    </div>
  );
}
