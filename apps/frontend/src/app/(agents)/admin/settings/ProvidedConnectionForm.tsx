'use client';

import { useState, type FormEvent } from 'react';

import { FormField } from '@/components/ui/FormField';
import { PasswordInput } from '@/components/features/auth/PasswordInput';
import { ModelStatusList } from '@/components/features/settings/ModelStatusList';
import { useT } from '@/components/providers/LocaleProvider';
import {
  createOperatorModelConnection,
  OPERATOR_MAX_NAME_CHARS,
  updateOperatorModelConnection,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { refusedModels, type ModelStatus } from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';
import { ErrorText } from '@/components/ui/ErrorText';

import { HeadingAbout } from '../console';
import {
  initialFields,
  isAccessDenied,
  newProvidedConnection,
  providedChanges,
  providedFailure,
  providedFieldProblems,
  providedKeyRequired,
  refusedFields,
  type ProvidedField,
  type ProvidedFields,
} from './providedModelsForm';

const inputClass = 'ui-input w-full';

type Translate = ReturnType<typeof useT>;
type Problems = Partial<Record<ProvidedField, true>>;

const PROBLEM_KEYS: Record<ProvidedField, TranslationKey> = {
  name: 'adminModels.invalid.name',
  base_url: 'connections.invalid.url',
  api_key: 'connections.invalid.key',
};

function actionLabel(busy: boolean, verify: boolean, t: Translate): string {
  if (busy) return t(verify ? 'connections.verifyingShort' : 'connections.busy');
  return t(verify ? 'connections.verifySave' : 'connections.save');
}

/** The form's name, and what saving it costs. */
function formHeading(editing: boolean, t: Translate) {
  return editing
    ? { name: t('adminModels.form.editTitle'), about: t('adminModels.form.verifyNote') }
    : { name: t('adminModels.form.addTitle'), about: t('adminModels.form.createNote') };
}

/** A key that is not required is one kept as it is. */
function keyField(required: boolean, t: Translate) {
  return required ? { 'aria-required': true } : { placeholder: t('connections.keyKept') };
}

async function submit(
  connection: OperatorModelConnection | undefined,
  fields: ProvidedFields,
): Promise<OperatorModelConnection | null> {
  if (!connection) return createOperatorModelConnection(newProvidedConnection(fields));
  const changes = providedChanges(connection, fields);
  // Closing an unchanged editor sends nothing.
  return Object.keys(changes).length ? updateOperatorModelConnection(connection.id, changes) : null;
}

/**
 * The connection offers whatever models the provider lists for the key, so the form asks for none.
 * Saving verifies every model before anything is stored, which can take minutes and cannot be
 * cancelled once sent; a refusal keeps every input.
 */
export function ProvidedConnectionForm({
  connection: edited,
  onSaved,
  onCancel,
  onAccessDenied,
}: {
  connection?: OperatorModelConnection;
  /** `null`: nothing was changed. */
  onSaved: (saved: OperatorModelConnection | null) => void;
  onCancel: () => void;
  onAccessDenied?: (cause: unknown) => void;
}) {
  const t = useT();
  // As it was when the form opened: what differs from that is what was changed here, whatever the
  // list has read since.
  const [connection] = useState(edited);
  const [fields, setFields] = useState<ProvidedFields>(() => initialFields(connection));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [problems, setProblems] = useState<Problems>({});
  const [results, setResults] = useState<ModelStatus[]>([]);
  const mounted = useMountedRef();

  const current: ProvidedFields = {
    name: fields.name.trim(),
    base_url: fields.base_url.trim(),
    key: fields.key.trim(),
  };
  const keyRequired = providedKeyRequired(connection, current);
  // Saving a new key or Base URL calls the provider, which can take minutes.
  const verify = keyRequired || current.key !== '';
  // A blank key is refused on an edit only when the Base URL moved.
  const keyAgain = Boolean(connection) && !current.key;
  const problem = (field: ProvidedField) => {
    if (!problems[field]) return '';
    return t(
      field === 'api_key' && keyAgain ? 'adminModels.invalid.keyAgain' : PROBLEM_KEYS[field],
    );
  };

  /** An edit clears a refusal's results: they described the form as it was. */
  function edit(change: Partial<ProvidedFields>) {
    setFields((value) => ({ ...value, ...change }));
    setResults([]);
    setProblems({});
    setError('');
  }

  function failed(cause: unknown) {
    if (isAccessDenied(cause)) onAccessDenied?.(cause);
    setResults(refusedModels(cause) ?? []);
    setProblems(refusedFields(cause));
    setError(providedFailure(cause, t));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const found = providedFieldProblems(current, keyRequired);
    const invalid = Object.keys(found).length > 0;
    setProblems(found);
    setResults([]);
    setError(invalid ? t('connections.invalid') : '');
    if (invalid) return;
    setBusy(true);
    try {
      const saved = await submit(connection, current);
      if (mounted.current) onSaved(saved);
    } catch (cause) {
      if (mounted.current) failed(cause);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const heading = formHeading(Boolean(connection), t);
  const incomplete = !current.name || !current.base_url || (keyRequired && !current.key);

  return (
    <form
      onSubmit={(event) => void save(event)}
      noValidate
      aria-label={heading.name}
      className="mt-4 space-y-4 rounded-xl border border-border p-4"
    >
      <HeadingAbout {...heading}>
        <h3 className="text-sm font-semibold">{heading.name}</h3>
      </HeadingAbout>
      <fieldset disabled={busy} aria-label={heading.name} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <FormField
            label={t('adminModels.form.name')}
            about={t('adminModels.form.nameHint')}
            error={problem('name')}
          >
            <input
              className={inputClass}
              value={fields.name}
              onChange={(event) => edit({ name: event.target.value })}
              maxLength={OPERATOR_MAX_NAME_CHARS}
              autoComplete="off"
            />
          </FormField>
          <FormField label={t('connections.url')} error={problem('base_url')}>
            <input
              className={inputClass}
              type="url"
              value={fields.base_url}
              onChange={(event) => edit({ base_url: event.target.value })}
              maxLength={2048}
              placeholder="https://api.example.com/v1"
              autoComplete="off"
              spellCheck={false}
            />
          </FormField>
        </div>
        <FormField
          label={t('connections.key')}
          about={t('adminModels.form.keyHint')}
          // Another Base URL needs the key entered again.
          hint={connection && keyRequired ? t('adminModels.invalid.keyAgain') : undefined}
          error={problem('api_key')}
        >
          <PasswordInput
            className={inputClass}
            toggleLabels={{ show: t('connections.showKey'), hide: t('connections.hideKey') }}
            value={fields.key}
            onChange={(event) => edit({ key: event.target.value })}
            maxLength={4096}
            autoComplete="new-password"
            spellCheck={false}
            {...keyField(keyRequired, t)}
          />
        </FormField>
      </fieldset>
      <div role="status" aria-live="polite">
        {busy && verify ? (
          <p className="text-sm text-secondary">{t('adminModels.form.verifying')}</p>
        ) : null}
      </div>
      {error ? (
        <ErrorText role="alert" className="text-sm">
          {error}
        </ErrorText>
      ) : null}
      {results.length ? (
        <ModelStatusList statuses={results} notUsable={t('adminModels.form.notVerified')} />
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="submit"
          disabled={busy || incomplete}
          aria-busy={busy || undefined}
          className="ui-button ui-button-primary"
        >
          {actionLabel(busy, verify, t)}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={busy}
          className="ui-button ui-button-secondary"
        >
          {t('connections.cancel')}
        </button>
      </div>
    </form>
  );
}
