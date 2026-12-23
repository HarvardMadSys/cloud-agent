'use client';

import { useId, useState, type FormEvent, type ReactNode } from 'react';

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

const inputClass = 'ui-input mt-1 block w-full rounded-lg';

type Translate = ReturnType<typeof useT>;
type Problems = Partial<Record<ProvidedField, true>>;

const PROBLEM_KEYS: Record<ProvidedField, TranslationKey> = {
  name: 'adminModels.invalid.name',
  base_url: 'connections.invalid.url',
  api_key: 'connections.invalid.key',
};

/** Moving the connection to another Base URL needs the key entered again. */
function keyHint(connection: OperatorModelConnection | undefined, keyRequired: boolean) {
  return connection && keyRequired ? 'adminModels.form.keyAgainHint' : 'adminModels.form.keyHint';
}

function actionLabel(busy: boolean, verify: boolean, t: Translate): string {
  if (busy) return t(verify ? 'connections.verifyingShort' : 'connections.busy');
  return t(verify ? 'connections.verifySave' : 'connections.save');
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

function Field({
  label,
  hint,
  problem,
  children,
}: {
  label: string;
  hint?: string;
  problem: string;
  children: (
    inputId: string,
    describedBy: string | undefined,
    invalid: true | undefined,
  ) => ReactNode;
}) {
  const id = useId();
  const described = [problem ? `${id}-problem` : '', hint ? `${id}-hint` : '']
    .filter(Boolean)
    .join(' ');
  return (
    <div>
      <label htmlFor={`${id}-input`} className="block text-sm font-medium">
        {label}
      </label>
      {children(`${id}-input`, described || undefined, problem ? true : undefined)}
      {problem ? (
        <p id={`${id}-problem`} className="mt-1 text-xs leading-5 text-status-error">
          {problem}
        </p>
      ) : null}
      {hint ? (
        <p id={`${id}-hint`} className="mt-1 text-xs leading-5 text-secondary">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/**
 * The connection offers whatever models the provider lists for the key, so the form asks for none.
 * Saving verifies every model before anything is stored, which can take minutes and cannot be
 * cancelled once sent; a refusal keeps every input.
 */
export function ProvidedConnectionForm({
  connection,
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

  const incomplete = !current.name || !current.base_url || (keyRequired && !current.key);

  return (
    <form
      onSubmit={(event) => void save(event)}
      noValidate
      aria-label={t(connection ? 'adminModels.form.editTitle' : 'adminModels.form.addTitle')}
      className="mt-4 space-y-4 rounded-xl border border-border p-4"
    >
      <fieldset disabled={busy} className="space-y-4">
        <legend className="text-sm font-semibold">
          {t(connection ? 'adminModels.form.editTitle' : 'adminModels.form.addTitle')}
        </legend>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label={t('adminModels.form.name')}
            hint={t('adminModels.form.nameHint')}
            problem={problem('name')}
          >
            {(inputId, describedBy, invalid) => (
              <input
                id={inputId}
                className={inputClass}
                value={fields.name}
                onChange={(event) => edit({ name: event.target.value })}
                maxLength={OPERATOR_MAX_NAME_CHARS}
                autoComplete="off"
                aria-invalid={invalid}
                aria-describedby={describedBy}
              />
            )}
          </Field>
          <Field label={t('connections.url')} problem={problem('base_url')}>
            {(inputId, describedBy, invalid) => (
              <input
                id={inputId}
                className={inputClass}
                type="url"
                value={fields.base_url}
                onChange={(event) => edit({ base_url: event.target.value })}
                maxLength={2048}
                placeholder="https://api.example.com/v1"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={invalid}
                aria-describedby={describedBy}
              />
            )}
          </Field>
        </div>
        <Field
          label={t('connections.key')}
          hint={t(keyHint(connection, keyRequired))}
          problem={problem('api_key')}
        >
          {(inputId, describedBy, invalid) => (
            <PasswordInput
              id={inputId}
              className={inputClass}
              toggleLabels={{ show: t('connections.showKey'), hide: t('connections.hideKey') }}
              value={fields.key}
              onChange={(event) => edit({ key: event.target.value })}
              maxLength={4096}
              autoComplete="new-password"
              spellCheck={false}
              placeholder={keyRequired ? undefined : t('connections.keyKept')}
              aria-required={keyRequired || undefined}
              aria-invalid={invalid}
              aria-describedby={describedBy}
            />
          )}
        </Field>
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
      <p className="text-xs leading-5 text-secondary">
        {t(connection ? 'adminModels.form.verifyNote' : 'adminModels.form.createNote')}
      </p>
    </form>
  );
}
