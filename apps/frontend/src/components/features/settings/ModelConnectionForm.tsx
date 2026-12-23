'use client';

import { FormField } from '@/components/ui/FormField';
import { ErrorIcon, ErrorText } from '@/components/ui/ErrorText';
import { useState, type FormEvent } from 'react';
import { useT } from '@/components/providers';
import { PasswordInput } from '@/components/features/auth/PasswordInput';
import {
  createModelConnection,
  invalidFields,
  refusedModels,
  takenModel,
  updateModelConnection,
  type ModelChecks,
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
  modelsToVerify,
  needsVerification,
  newConnection,
  rebased,
  withModel,
  type ConnectionField,
  type ConnectionFields,
} from './modelConnectionChanges';

const inputClass = 'ui-input w-full';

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

function keyPlaceholder(editing: boolean, needed: boolean, t: Translate): string | undefined {
  if (!editing) return undefined;
  return t(needed ? 'connections.keyForChangedUrl' : 'connections.keyKept');
}

/**
 * An edit runs through `operate`: an answer another change overtook is `undefined`. `onChecks` is
 * for a save that verifies.
 */
async function submit(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
  operate: Operate,
  onChecks?: (checks: ModelChecks) => void,
): Promise<ModelConnection | undefined> {
  if (!connection)
    return operate(null, () => createModelConnection(newConnection(fields), onChecks));
  const changes = connectionChanges(connection, fields);
  // Closing an unchanged editor must not replay its old snapshot over an update that completed
  // while it was open.
  if (!Object.keys(changes).length) return undefined;
  return operate(connection, () => updateModelConnection(connection.id, changes, onChecks));
}

/**
 * What the key is for, or that it has to be typed again. The two are of a length and take the same
 * place, so the fields below stay where they are.
 */
function KeyHint({ retype }: { retype: boolean }) {
  const t = useT();
  return (
    <span aria-live="polite" className={retype ? 'text-status-error' : undefined}>
      {retype ? <ErrorIcon className="mr-1 align-[-0.15em]" /> : null}
      {t(retype ? 'connections.keyRetype' : 'connections.secretHint')}
    </span>
  );
}

/** That the provider is being asked, how long it may take, and how many models are done. */
function Verifying({ checks }: { checks: ModelChecks }) {
  const t = useT();
  const states = Object.values(checks);
  const checked = states.filter((state) => state === 'checked').length;
  return (
    <div className="text-[13px] leading-5 text-secondary">
      <p>{t('connections.verifying')}</p>
      <p className="tabular-nums">
        {t('connections.checkedCount', { checked, total: states.length })}
      </p>
    </div>
  );
}

/**
 * Add or edit a connection. **Verify and save** verifies before anything is stored; a refusal
 * keeps every input, with each model's result on its chip, where its progress was. A save in flight
 * cannot be cancelled: the server may still commit it. The saved key is never sent to another Base
 * URL, so changing the URL needs a key typed here. A newer `connection` changes the fields the
 * owner left alone; where it takes a typed key, the form says so and is not saved until the key
 * field is filled or edited.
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
  const [name, setName] = useState(connection?.name ?? '');
  const [url, setUrl] = useState(connection?.base_url ?? '');
  const [key, setKey] = useState('');
  const [models, setModels] = useState<string[]>(connection?.models ?? []);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [problems, setProblems] = useState<Problems>({});
  const [results, setResults] = useState<Record<string, ModelStatus>>({});
  const [checks, setChecks] = useState<ModelChecks>({});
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
    // A model still in the line gets its chip now, to show its progress like the others.
    setModels(fields.models);
    setDraft('');
    // As the server will report them, so the chips take their height once.
    const waiting = modelsToVerify(connection, fields).map((model) => [model, 'waiting']);
    setChecks(Object.fromEntries(waiting));
    setBusy(true);
    try {
      const onChecks = (now: ModelChecks) => {
        if (mounted.current) setChecks(now);
      };
      const saved = await submit(connection, fields, operate, verify ? onChecks : undefined);
      if (!mounted.current) return;
      setKey('');
      onSaved(saved ?? null);
    } catch (cause) {
      if (!mounted.current) {
        onUnsaid(fields.name, cause, failureElsewhere(cause, t));
        return;
      }
      const refused = refusedModels(cause) ?? [];
      setResults(Object.fromEntries(refused.map((status) => [status.model, status])));
      setProblems(serverProblems(cause));
      setError(failureMessage(cause, t));
    } finally {
      if (mounted.current) {
        setChecks({});
        setBusy(false);
      }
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
            <FormField label={t('connections.name')} error={problem('name')}>
              <input
                readOnly={busy}
                className={inputClass}
                value={name}
                onChange={(event) => edited(setName)(event.target.value)}
                maxLength={64}
                // The control that opened the form is gone or disabled now.
                autoFocus
                autoComplete="off"
              />
            </FormField>
            <FormField label={t('connections.url')} error={problem('base_url')}>
              <input
                readOnly={busy}
                className={inputClass}
                type="url"
                value={url}
                onChange={(event) => edited(setUrl)(event.target.value)}
                maxLength={512}
                placeholder="https://api.example.com/v1"
                autoComplete="off"
                spellCheck={false}
              />
            </FormField>
          </div>
          <FormField
            label={t('connections.key')}
            hint={<KeyHint retype={retype} />}
            error={problem('api_key')}
          >
            <PasswordInput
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
              placeholder={keyPlaceholder(Boolean(connection), needsKey, t)}
            />
          </FormField>
          <ModelIdsField
            models={models}
            draft={draft}
            max={maxModels}
            results={results}
            checks={checks}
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
        {/* Not atomic: a new count is read by itself. */}
        <div role="status" aria-live="polite" aria-atomic="false">
          {busy && verify ? <Verifying checks={checks} /> : null}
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
            className="ui-button ui-button-primary aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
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
        {verify ? (
          <p className="max-w-xl text-pretty text-[13px] leading-5 text-secondary">
            {t('connections.billing')}
          </p>
        ) : null}
      </form>
    </SettingsGroup>
  );
}
