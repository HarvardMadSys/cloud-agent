'use client';

import { useState } from 'react';

import { PasswordInput } from '@/components/features/auth/PasswordInput';
import { ModelStatusList } from '@/components/features/settings/ModelStatusList';
import { useT } from '@/components/providers/LocaleProvider';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import {
  createOperatorModelConnection,
  OPERATOR_MAX_NAME_CHARS,
  updateOperatorModelConnection,
  type OperatorModelConnection,
} from '@/lib/api/adminOperatorModels';
import { refusedModels, type ModelStatus } from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { Refusal } from '@/lib/utils/errors';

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
} from './connectionForm';

const inputClass = 'ui-input w-full';

type Translate = ReturnType<typeof useT>;
type Problems = Partial<Record<ProvidedField, true>>;

const PROBLEM_KEYS: Record<ProvidedField, TranslationKey> = {
  name: 'adminModels.invalid.name',
  base_url: 'connections.invalid.url',
  api_key: 'connections.invalid.key',
};

function actionLabel(adding: boolean, busy: boolean, verify: boolean, t: Translate): string {
  if (busy) return t(verify ? 'connections.verifyingShort' : 'connections.busy');
  if (adding) return t('adminModels.form.add');
  return t(verify ? 'connections.verifySave' : 'connections.save');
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
export function ConnectionDialog({
  connection: edited,
  onSaved,
  onCancel,
  onAccessDenied,
}: {
  connection?: OperatorModelConnection;
  /** `null`: nothing was changed. */
  onSaved: (saved: OperatorModelConnection | null) => void;
  onCancel: () => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  // As it was when the form opened: what differs from that is what was changed here, whatever the
  // list has read since.
  const [connection] = useState(edited);
  const [fields, setFields] = useState<ProvidedFields>(() => initialFields(connection));
  const { busy, error, run, clear } = useAction((cause) => providedFailure(cause, t));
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
    clear();
  }

  async function save() {
    const found = providedFieldProblems(current, keyRequired);
    setProblems(found);
    setResults([]);
    if (Object.keys(found).length > 0) throw new Refusal('connections.invalid');
    try {
      const saved = await submit(connection, current);
      if (mounted.current) onSaved(saved);
    } catch (cause) {
      if (mounted.current) {
        if (isAccessDenied(cause)) onAccessDenied();
        setResults(refusedModels(cause) ?? []);
        setProblems(refusedFields(cause));
      }
      throw cause;
    }
  }

  const incomplete = !current.name || !current.base_url || (keyRequired && !current.key);
  const working = Boolean(busy);

  return (
    <DialogFrame
      size="md"
      title={
        connection
          ? t('adminModels.form.edit', { name: connection.name })
          : t('adminModels.form.addTitle')
      }
      closeLabel={t('adminModels.close')}
      onClose={onCancel}
      busy={working}
      initialFocus="input"
      onSubmit={(event) => {
        event.preventDefault();
        void run(save);
      }}
      noValidate
      footer={
        <>
          <button
            type="button"
            onClick={onCancel}
            disabled={working}
            className="ui-button ui-button-secondary"
          >
            {t('connections.cancel')}
          </button>
          <button
            type="submit"
            disabled={incomplete}
            aria-disabled={working}
            aria-busy={working}
            className="ui-button ui-button-primary ui-button-held"
          >
            {actionLabel(!connection, working, verify, t)}
          </button>
        </>
      }
    >
      <fieldset disabled={working} className="space-y-4">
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
            className={`${inputClass} font-mono`}
            type="url"
            value={fields.base_url}
            onChange={(event) => edit({ base_url: event.target.value })}
            maxLength={2048}
            placeholder="https://api.example.com/v1"
            autoComplete="off"
            spellCheck={false}
          />
        </FormField>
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
      {verify ? (
        <p role="status" className="mt-4 text-[13px] leading-5 text-secondary">
          {t(
            working
              ? 'adminModels.form.verifying'
              : connection
                ? 'adminModels.form.verifyNote'
                : 'adminModels.form.createNote',
          )}
        </p>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
      {results.length ? (
        <ModelStatusList statuses={results} notUsable={t('adminModels.form.notVerified')} />
      ) : null}
    </DialogFrame>
  );
}
