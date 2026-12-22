'use client';

import { ErrorIcon, ErrorText } from '@/components/ui/ErrorText';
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
  rebased,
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

/** The same once the form has gone, and with it the fields a message points at. */
function failureElsewhere(cause: unknown, t: Translate): string {
  return invalidFields(cause) ? t('connections.error') : failureMessage(cause, t);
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

function keyPlaceholder(needed: boolean, t: Translate): string {
  return t(needed ? 'connections.keyForChangedUrl' : 'connections.keyKept');
}

/** An edit runs through `operate`: an answer another change overtook is `undefined`. */
async function submit(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
  operate: Operate,
): Promise<ModelConnection | undefined> {
  if (!connection) return operate(null, () => createModelConnection(newConnection(fields)));
  const changes = connectionChanges(connection, fields);
  // Closing an unchanged editor must not replay its old snapshot over an update that completed
  // while it was open.
  if (!Object.keys(changes).length) return undefined;
  return operate(connection, () => updateModelConnection(connection.id, changes));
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
 * What the key is for, or that it has to be typed again. The two are of a length and take the same
 * place, so the fields below stay where they are.
 */
function KeyHint({ id, retype }: { id: string; retype: boolean }) {
  const t = useT();
  return (
    <p
      id={id}
      aria-live="polite"
      className={`-mt-2.5 text-[13px] leading-5 ${retype ? 'text-status-error' : 'text-secondary'}`}
    >
      {retype ? <ErrorIcon className="mr-1 align-[-0.15em]" /> : null}
      {t(retype ? 'connections.keyRetype' : 'connections.secretHint')}
    </p>
  );
}

/**
 * Add or edit a connection. **Verify and save** verifies before anything is stored; a refusal
 * keeps every input, with each model's result on its chip. A save in flight cannot be cancelled:
 * the server may still commit it. The saved key is never sent to another Base URL, so changing the
 * URL needs a key typed here. A newer `connection` changes the fields the owner left alone; where
 * it takes a typed key, the form says so and is not saved until the key field is filled or edited.
 */
export function ModelConnectionForm({
  connection,
  maxModels,
  operate,
  onSaved,
  onCancel,
  onUnsaid,
}: {
  connection?: ModelConnection;
  maxModels: number;
  operate: Operate;
  /** `null`: saved, but another change overtook its answer; the page re-reads. */
  onSaved: (connection: ModelConnection | null) => void;
  onCancel: () => void;
  /** The save failed after the form had gone; `typed` is the name in it. */
  onUnsaid: (typed: string, cause: unknown, message: string) => void;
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
  const [base, setBase] = useState(connection);
  // The Base URL changed elsewhere, and the key typed for the one before went with it.
  const [retype, setRetype] = useState(false);
  if (connection && base && connection.updated_at !== base.updated_at) {
    const next = rebased({ name, base_url: url, models, key }, base, connection);
    setBase(connection);
    setName(next.name);
    setUrl(next.base_url);
    setModels(next.models);
    setKey(next.key);
    setRetype((before) => before || next.key !== key);
  }

  const fields: ConnectionFields = {
    name: name.trim(),
    base_url: url.trim(),
    models: withModel(models, draft),
    key: key.trim(),
  };
  const verify = needsVerification(connection, fields);
  const needsKey = keyRequired(connection, fields, retype);
  const source = modelListSource(connection, fields);
  const { suggestions, load, stop } = useModelSuggestions(
    'request' in source ? source.request : null,
  );
  const problem = (field: ConnectionField) => (problems[field] ? t(PROBLEM_KEYS[field]) : '');

  /** An edit after a refusal clears its results, which described the form as it was. */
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
      if (!mounted.current) {
        onUnsaid(fields.name, cause, failureElsewhere(cause, t));
        return;
      }
      const refused = refusedModels(cause) ?? [];
      // On the list as it is now: a newer version may have come meanwhile.
      setModels((current) => withModel(current, draft));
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
        {/* Read-only and aria-disabled rather than disabled while saving, so focus stays. */}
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
                onChange={(event) => {
                  setRetype(false);
                  edited(setKey)(event.target.value);
                }}
                maxLength={4096}
                autoComplete="new-password"
                spellCheck={false}
                required={needsKey}
                placeholder={connection && keyPlaceholder(needsKey, t)}
                aria-invalid={describedBy ? true : undefined}
                aria-describedby={describedBy ? `${describedBy} ${keyHint}` : keyHint}
              />
            )}
          </Field>
          <KeyHint id={keyHint} retype={retype} />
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
