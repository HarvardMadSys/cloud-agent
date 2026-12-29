'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import type { TaskActions } from './useTaskActions';

export function RenameTaskDialog({
  name,
  actions: { busy, error, rename },
  returnFocus,
  onClose,
}: {
  /** The task's name now. */
  name: string;
  actions: Pick<TaskActions, 'busy' | 'error' | 'rename'>;
  returnFocus: RefObject<HTMLElement>;
  onClose: () => void;
}) {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState(name);
  useEffect(() => input.current?.select(), []);
  return (
    <DialogFrame
      size="md"
      title={t('taskActions.renameTitle')}
      closeLabel={t('taskActions.close')}
      onClose={onClose}
      busy={busy}
      initialFocus="input"
      returnFocus={returnFocus}
      onSubmit={(event) => {
        event.preventDefault();
        if (title.trim()) rename(title);
      }}
      footer={
        <>
          <Button look="ghost" disabled={busy} onClick={onClose}>
            {t('taskActions.cancel')}
          </Button>
          <Button look="primary" type="submit" disabled={!title.trim()} busy={busy}>
            {t(busy ? 'taskActions.saving' : 'taskActions.save')}
          </Button>
        </>
      }
    >
      <FormField label={t('taskActions.title')}>
        <input
          ref={input}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          maxLength={160}
          required
          readOnly={busy}
          className="ui-input w-full"
        />
      </FormField>
      {error && (
        <ErrorText role="alert" className="mt-3 text-sm">
          {error}
        </ErrorText>
      )}
    </DialogFrame>
  );
}
