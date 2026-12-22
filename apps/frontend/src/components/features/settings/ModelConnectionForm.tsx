'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { PasswordInput } from '@/components/features/auth/PasswordInput';
import {
  createModelConnection,
  invalidFields,
  refusedModels,
  takenModel,
  updateModelConnection,
  type ModelConnection,
  type ModelStatus,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { useMountedRef } from '@/lib/useMountedRef';
import { ModelIdsField } from './ModelIdsField';
import { SettingsGroup } from './layout';
import type { Operate } from './connectionOps';
import { useModelSuggestions } from './useModelSuggestions';
import {
  connectionChanges,
  fieldProblems,
  keyRequired,
  modelListSource,
  needsVerification,
  newConnection,
  withModel,
  type ConnectionField,
  type ConnectionFields,
} from './modelConnectionChanges';

const inputClass =
  'ui-input mt-1.5 block min-h-9 w-full rounded-lg [@media(pointer:coarse)]:min-h-11';

type Translate = ReturnType<typeof useT>;
type Problems = Partial<Record<ConnectionField, true>>;

const PROBLEM_KEYS = {
  name: 'connections.invalid.name',
  base_url: 'connections.invalid.url',
  api_key: 'connections.invalid.key',
  models: 'connections.invalid.model',
} as const satisfies Record<ConnectionField, string>;

/** Why a save failed, in the owner's words; never the raw failure, which may echo input. */
function failureMessage(cause: unknown, t: Translate): string {
  if (refusedModels(cause)) return t('connections.refused');
  if (invalidFields(cause)) return t('connections.invalid');
  if (cause instanceof APIError) {
    if (cause.code === 'model_connection_check_limit') return t('connections.limited');
    if (cause.code === 'model_connection_changed') return t('connections.changed');
    if (cause.code === 'model_connection_name_taken') return t('connections.nameTaken');
    const taken = takenModel(cause);
    if (cause.code === 'model_connection_model_taken' && taken)
      return t('connections.modelTaken', { model: taken.model, name: taken.connection });
    if (cause.code === 'model_connection_verification_timeout') return t('connections.timedOut');
  }
  return t('connections.error');
}

/** The fields a refused request named, as the form's own field names. */
function serverProblems(cause: unknown): Problems {
  const problems: Problems = {};
  for (const field of invalidFields(cause) ?? []) {
    const name = field.split('.')[0] as ConnectionField;
    if (name in PROBLEM_KEYS) problems[name] = true;
  }
  return problems;
}

/**
 * Whether the form can be saved yet: every field filled, the key too where one
 * is needed (`keyRequired`), within the model limit.
 */
function incomplete(
  fields: ConnectionFields,
  connection: ModelConnection | undefined,
  maxModels: number,
): boolean {
  if (!fields.name || !fields.base_url || !fields.models.length) return true;
  return fields.models.length > maxModels || (keyRequired(connection, fields) && !fields.key);
}

function actionLabel(busy: boolean, verify: boolean, t: Translate): string {
  if (busy) return t(verify ? 'connections.verifyingShort' : 'connections.busy');
  return t(verify ? 'connections.verifySave' : 'connections.save');
}

/**
 * The save itself: verified by the server first when it reaches a new endpoint
 * or model. An edit runs through `operate`, so an answer that another change
 * to the same connection overtook is not applied (`undefined`).
 */
async function submit(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
  operate: Operate,
): Promise<ModelConnection | undefined> {
  if (!connection) return operate('new', () => createModelConnection(newConnection(fields)));
  const changes = connectionChanges(connection, fields);
  // Closing an unchanged editor must not replay its old snapshot over a
  // disable or another update that completed while the editor was open.
  if (!Object.keys(changes).length) return undefined;
  return operate(connection.id, () => updateModelConnection(connection.id, changes));
}

/** A labelled input with its field-level problem, if any. */
function Field({
  label,
  problem,
  children,
}: {
  label: string;
  problem: string;
  children: (describedBy: string | undefined, inputId: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div>
      <label
        htmlFor={`${id}-input`}
        className="block text-[13px] font-medium leading-5 text-secondary"
      >
        {label}
      </label>
      {children(problem ? id : undefined, `${id}-input`)}
      {problem ? (
        <ErrorText id={id} className="mt-1 text-[13px] leading-5">
          {problem}
        </ErrorText>
      ) : null}
    </div>
  );
}

/**
 * Add or edit a connection: a name, a Base URL, a write-only key and model
 * IDs. **Verify and save** verifies before anything is stored; a refusal
 * keeps every input, with each model's result on its chip, to fix and retry.
 * A rename or removing models saves without calling the provider. While a
 * save runs it cannot be cancelled: the server may still commit it. An edit
 * may leave the key blank to keep the saved one, but only at its saved Base
 * URL: the saved key never goes anywhere else, so a changed Base URL is saved
 * only with a key typed here.
 *
 * Model IDs can be picked from the provider's own list, loaded on request
 * with the Base URL and key in the form (an edit at its saved Base URL may
 * leave the key blank). Loading saves nothing and proves nothing; a save
 * aborts a load still in flight.
 */
export function ModelConnectionForm({
  connection,
  maxModels,
  operate,
  onSaved,
  onCancel,
}: {
  connection?: ModelConnection;
  maxModels: number;
  operate: Operate;
  /** `null`: saved, but another change overtook its answer; the page re-reads. */
  onSaved: (connection: ModelConnection | null) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const keyHint = useId();
  const [name, setName] = useState(connection?.name ?? '');
  const [url, setUrl] = useState(connection?.base_url ?? '');
  const [key, setKey] = useState('');
  const [models, setModels] = useState<string[]>(connection?.models ?? []);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [problems, setProblems] = useState<Problems>({});
  const [results, setResults] = useState<Record<string, ModelStatus>>({});
  const mounted = useMountedRef();

  const fields: ConnectionFields = {
    name: name.trim(),
    base_url: url.trim(),
    models: withModel(models, draft),
    key: key.trim(),
  };
  const verify = needsVerification(connection, fields);
  const needsKey = keyRequired(connection, fields);
  const source = modelListSource(connection, fields);
  const { suggestions, load, stop } = useModelSuggestions(
    'request' in source ? source.request : null,
  );
  const problem = (field: ConnectionField) => (problems[field] ? t(PROBLEM_KEYS[field]) : '');

  /** Any edit after a refusal: its results described the form as it was. */
  function edited<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setResults({});
      setProblems({});
      setError('');
    };
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const found = fieldProblems(fields);
    if (needsKey && !fields.key) found.api_key = true;
    const invalid = Object.keys(found).length > 0;
    setProblems(found);
    setResults({});
    setError(invalid ? t('connections.invalid') : '');
    if (invalid) return;
    stop();
    setBusy(true);
    try {
      const saved = await submit(connection, fields, operate);
      if (!mounted.current) return;
      setKey('');
      onSaved(saved ?? null);
    } catch (cause) {
      if (!mounted.current) return;
      const refused = refusedModels(cause) ?? [];
      setModels(fields.models);
      setDraft('');
      setResults(Object.fromEntries(refused.map((status) => [status.model, status])));
      setProblems(serverProblems(cause));
      setError(failureMessage(cause, t));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <SettingsGroup>
      <form onSubmit={(event) => void save(event)} noValidate className="space-y-4 p-4">
        {/* The fields are read-only while the connection is saved, not
          disabled, and Save is only marked aria-disabled: Enter in a field
          submits the form, and a browser takes focus from a disabled control. */}
        <fieldset className="flex flex-col gap-4">
          <legend className="sr-only">
            {t(connection ? 'connections.edit' : 'connections.add')}
          </legend>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t('connections.name')} problem={problem('name')}>
              {(describedBy, inputId) => (
                <input
                  id={inputId}
                  readOnly={busy}
                  className={inputClass}
                  value={name}
                  onChange={(event) => edited(setName)(event.target.value)}
                  maxLength={64}
                  // The control that opened the form is gone or disabled now.
                  autoFocus
                  autoComplete="off"
                  aria-invalid={describedBy ? true : undefined}
                  aria-describedby={describedBy}
                />
              )}
            </Field>
            <Field label={t('connections.url')} problem={problem('base_url')}>
              {(describedBy, inputId) => (
                <input
                  id={inputId}
                  readOnly={busy}
                  className={inputClass}
                  type="url"
                  value={url}
                  onChange={(event) => edited(setUrl)(event.target.value)}
                  maxLength={512}
                  placeholder="https://api.example.com/v1"
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={describedBy ? true : undefined}
                  aria-describedby={describedBy}
                />
              )}
            </Field>
          </div>
          <Field label={t('connections.key')} problem={problem('api_key')}>
            {(describedBy, inputId) => (
              <PasswordInput
                id={inputId}
                readOnly={busy}
                className={inputClass}
                toggleLabels={{ show: t('connections.showKey'), hide: t('connections.hideKey') }}
                value={key}
                onChange={(event) => edited(setKey)(event.target.value)}
                maxLength={4096}
                autoComplete="new-password"
                spellCheck={false}
                required={needsKey}
                placeholder={
                  connection
                    ? t(needsKey ? 'connections.keyForChangedUrl' : 'connections.keyKept')
                    : undefined
                }
                aria-invalid={describedBy ? true : undefined}
                aria-describedby={describedBy ? `${describedBy} ${keyHint}` : keyHint}
              />
            )}
          </Field>
          <p id={keyHint} className="-mt-2.5 text-[13px] leading-5 text-secondary">
            {t('connections.secretHint')}
          </p>
          <ModelIdsField
            models={models}
            draft={draft}
            max={maxModels}
            results={results}
            invalid={Boolean(problems.models)}
            disabled={busy}
            suggest={{
              suggestions,
              missing: 'missing' in source ? source.missing : null,
              onLoad: () => void load(),
            }}
            onModels={edited(setModels)}
            onDraft={edited(setDraft)}
          />
        </fieldset>
        <div role="status" aria-live="polite">
          {busy && verify ? (
            <p className="text-[13px] leading-5 text-secondary">{t('connections.verifying')}</p>
          ) : null}
        </div>
        {error ? (
          <ErrorText role="alert" className="text-[13px] leading-5">
            {error}
          </ErrorText>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={!busy && incomplete(fields, connection, maxModels)}
            aria-disabled={busy}
            className="ui-button ui-button-primary min-h-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
          >
            {actionLabel(busy, verify, t)}
          </button>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="ui-button ui-button-secondary min-h-8 [@media(pointer:coarse)]:min-h-11"
          >
            {t('connections.cancel')}
          </button>
        </div>
        {verify ? (
          <p className="max-w-xl text-pretty text-[13px] leading-5 text-secondary">
            {t('connections.billing')}
          </p>
        ) : null}
      </form>
    </SettingsGroup>
  );
}
