'use client';

import { useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import {
  OPERATOR_MAX_DESCRIPTION_CHARS,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { useAction } from '@/lib/useAction';

import { changeNotes } from './changeNotes';
import { isAccessDenied, providedFailure, withDescriptions } from './connectionForm';

/**
 * What owners read about each model in the composer's Model menu. Saving sends what was written
 * here and calls no provider.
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
  const account = useSignedInAccount();
  const t = useT();
  const { model_notes: saved } = connection;
  const [descriptions, setDescriptions] = useState<Record<string, string>>({});
  const { busy, error, run } = useAction((cause) => providedFailure(cause, t));
  const before = (model: string) => saved?.[model]?.description ?? '';
  const text = (model: string) => descriptions[model] ?? before(model);

  async function save() {
    const written = Object.fromEntries(
      Object.entries(descriptions).filter(([model, now]) => now.trim() !== before(model)),
    );
    if (Object.keys(written).length === 0) {
      onClose();
      return;
    }
    try {
      onSaved(
        await changeNotes(account, connection.id, (notes) => withDescriptions(notes, written)),
      );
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
          <Button held={Boolean(busy)} onClick={onClose}>
            {t('connections.cancel')}
          </Button>
          <Button type="submit" look="primary" busy={Boolean(busy)}>
            {busy ? t('connections.busy') : t('connections.save')}
          </Button>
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
