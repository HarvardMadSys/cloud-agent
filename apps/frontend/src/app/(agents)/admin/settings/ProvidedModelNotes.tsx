'use client';

import { useId, useState, type FormEvent } from 'react';

import { useT } from '@/components/providers/LocaleProvider';
import type { ProvidedModelNoteApi } from '@/lib/api/agents/config';
import {
  OPERATOR_MAX_DESCRIPTION_CHARS,
  setOperatorModelNotes,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';

import { isAccessDenied, providedFailure } from './providedModelsForm';

type Notes = Record<string, ProvidedModelNoteApi>;

/** Each listed model's note as the form holds it: every model has a row. */
function formNotes(connection: OperatorModelConnection): Notes {
  return Object.fromEntries(
    connection.models.map((model) => [
      model,
      connection.model_notes?.[model] ?? { description: '', recommended: false },
    ]),
  );
}

/** What is sent: a row that says nothing is left out, and so has no note. */
function sentNotes(notes: Notes): Notes {
  return Object.fromEntries(
    Object.entries(notes)
      .map(([model, note]): [string, ProvidedModelNoteApi] => [
        model,
        { description: note.description.trim(), recommended: note.recommended },
      ])
      .filter(([, note]) => note.description || note.recommended),
  );
}

/**
 * What owners read about each model of a provided connection in the
 * composer's Model menu: a few words under it, and a Recommended tag. The
 * administrator writes all of it; a model without a note is shown by its id
 * alone. Saving replaces every note at once and calls no provider.
 */
export function ProvidedModelNotes({
  connection,
  locked,
  onChange,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  /** A form is open or the card is working: saving waits. */
  locked: boolean;
  onChange: (connection: OperatorModelConnection) => void;
  onAccessDenied?: (cause: unknown) => void;
}) {
  const t = useT();
  const id = useId();
  const [notes, setNotes] = useState<Notes>(() => formNotes(connection));
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');

  function edit(model: string, change: Partial<ProvidedModelNoteApi>) {
    setNotes((current) => ({ ...current, [model]: { ...current[model], ...change } }));
    setSaved(false);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setSaved(false);
    setError('');
    try {
      const answer = await setOperatorModelNotes(connection.id, sentNotes(notes));
      setNotes(formNotes(answer));
      onChange(answer);
      setSaved(true);
    } catch (cause) {
      if (isAccessDenied(cause)) onAccessDenied?.(cause);
      setError(providedFailure(cause, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void save(event)} aria-describedby={`${id}-intro`} className="mt-2">
      <p id={`${id}-intro`} className="text-xs leading-5 text-secondary">
        {t('adminModels.notes.intro', { max: OPERATOR_MAX_DESCRIPTION_CHARS })}
      </p>
      <ul className="mt-2 divide-y divide-border">
        {connection.models.map((model) => (
          <li key={model} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
            <span className="min-w-0 basis-full break-all font-mono text-[13px] sm:basis-40">
              {model}
            </span>
            <input
              type="text"
              className="ui-input min-h-11 min-w-0 flex-1 rounded-lg"
              aria-label={t('adminModels.notes.description', { model })}
              placeholder={t('adminModels.notes.placeholder')}
              maxLength={OPERATOR_MAX_DESCRIPTION_CHARS}
              value={notes[model]?.description ?? ''}
              onChange={(event) => edit(model, { description: event.target.value })}
            />
            <label className="inline-flex min-h-11 items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={notes[model]?.recommended ?? false}
                onChange={(event) => edit(model, { recommended: event.target.checked })}
                aria-label={t('adminModels.notes.recommendedLabel', { model })}
              />
              <span aria-hidden>{t('adminModels.notes.recommended')}</span>
            </label>
          </li>
        ))}
      </ul>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <button
          type="submit"
          className="ui-button ui-button-secondary min-h-11"
          disabled={busy || locked}
        >
          {busy ? t('connections.busy') : t('adminModels.notes.save')}
        </button>
        <p role="status" className="text-sm text-secondary">
          {saved ? t('adminModels.notes.saved') : ''}
        </p>
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-status-error">
          {error}
        </p>
      ) : null}
    </form>
  );
}
