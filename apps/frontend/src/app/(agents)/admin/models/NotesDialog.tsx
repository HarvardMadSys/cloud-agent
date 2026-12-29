'use client';

import { useState } from 'react';

import { useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import {
  OPERATOR_MAX_DESCRIPTION_CHARS,
  setOperatorModelNotes,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { useAction } from '@/lib/useAction';

import { isAccessDenied, providedFailure, sentNotes } from './connectionForm';

/**
 * What owners read about each model in the composer's Model menu. Saving replaces every note at
 * once and calls no provider.
 */
export function NotesDialog({
  connection,
  onSaved,
  onClose,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onSaved: (connection: OperatorModelConnection) => void;
  onClose: () => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const { model_notes: saved } = connection;
  const [descriptions, setDescriptions] = useState<Record<string, string>>({});
  const { busy, error, run } = useAction((cause) => providedFailure(cause, t));
  const text = (model: string) => descriptions[model] ?? saved?.[model]?.description ?? '';

  async function save() {
    const notes = connection.models.map((model) => [
      model,
      { description: text(model), recommended: saved?.[model]?.recommended ?? false },
    ]);
    try {
      onSaved(await setOperatorModelNotes(connection.id, sentNotes(Object.fromEntries(notes))));
    } catch (cause) {
      if (isAccessDenied(cause)) onAccessDenied();
      throw cause;
    }
  }

  return (
    <DialogFrame
      size="lg"
      title={t('adminModels.notes.title')}
      headerEnd={
        <About name={t('adminModels.notes.title')}>
          <p>{t('adminModels.notes.intro')}</p>
        </About>
      }
      closeLabel={t('adminModels.close')}
      onClose={onClose}
      busy={Boolean(busy)}
      initialFocus="input"
      onSubmit={(event) => {
        event.preventDefault();
        void run(save);
      }}
      footer={
        <>
          <button
            type="button"
            aria-disabled={Boolean(busy)}
            onClick={() => {
              if (!busy) onClose();
            }}
            className="ui-button ui-button-secondary ui-button-held"
          >
            {t('connections.cancel')}
          </button>
          <button
            type="submit"
            aria-disabled={Boolean(busy)}
            aria-busy={Boolean(busy)}
            className="ui-button ui-button-primary ui-button-held"
          >
            {busy ? t('connections.busy') : t('connections.save')}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {connection.models.map((model) => (
          <FormField
            key={model}
            label={<span className="break-all font-mono text-[13px]">{model}</span>}
          >
            <input
              type="text"
              className="ui-input w-full"
              aria-label={t('adminModels.notes.description', { model })}
              placeholder={t('adminModels.notes.placeholder')}
              maxLength={OPERATOR_MAX_DESCRIPTION_CHARS}
              value={text(model)}
              onChange={(event) =>
                setDescriptions((current) => ({ ...current, [model]: event.target.value }))
              }
            />
          </FormField>
        ))}
        {error ? (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        ) : null}
      </div>
    </DialogFrame>
  );
}
