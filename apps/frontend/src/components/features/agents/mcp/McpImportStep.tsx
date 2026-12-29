'use client';

import { useEffect, useId, useState } from 'react';
import { FormField } from '@/components/ui/FormField';
import { Fact, Facts } from '@/components/ui/Facts';
import {
  previewMcpImport,
  saveMcpImport,
  type McpImportDraftApi,
  type McpImportPreviewApi,
  type McpLocation,
  type McpConnectionApi,
} from '@/lib/api/mcp';
import { useAction } from '@/lib/useAction';
import { useT } from '@/components/providers';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { serviceText } from '@/lib/i18n/mcpServiceText';
import { noAnswer, ownWords, Refusal } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Callout } from '@/components/ui/Callout';
import '@/lib/i18n/dictionaries/mcpAdd';
import '@/lib/i18n/dictionaries/mcpServers';

/** What was added, and each server the save refused after the preview had offered it. */
export type McpAdded = (
  connections: McpConnectionApi[],
  refused?: McpImportPreviewApi['rejected'],
) => void;

/** What the service puts where a pasted secret has no value. */
const NOT_PROVIDED = '(not provided)';

/** A blank name shows as its card does once added. */
export function shownName(t: Translator, name: string): string {
  return name || t('mcpAdd.json.unnamed');
}

function DraftBody({ draft }: { draft: McpImportDraftApi }) {
  const t = useT();
  return (
    <Facts look="inline" className="mt-2 flex-col text-xs">
      <Fact label={t(draft.argv.length ? 'mcpServers.fact.command' : 'mcpAdd.json.address')}>
        <span className="font-mono">
          {draft.argv.length ? draft.argv.join(' ') : (draft.url ?? t('mcpAdd.json.none'))}
        </span>
      </Fact>
      {draft.env_names.length ? (
        <Fact label={t('mcpAdd.json.environment')}>{draft.env_names.join(', ')}</Fact>
      ) : null}
      {draft.headers.length ? (
        <Fact label={t('mcpAdd.json.headers')}>{draft.headers.join(', ')}</Fact>
      ) : null}
      {draft.secrets.map((secret) => (
        <Fact key={`${secret.target}:${secret.name}`} label={t('mcpAdd.json.secret')}>
          <span className="font-mono">
            {secret.name} → {secret.target} = {serviceText(t, secret.value)}
          </span>
        </Fact>
      ))}
      {draft.paths.length ? (
        <Fact label={t('mcpAdd.json.paths')}>{draft.paths.join(', ')}</Fact>
      ) : null}
      {draft.package ? (
        <Fact label={t('mcpAdd.json.package')}>
          {draft.package.runner} · {draft.package.ecosystem}
        </Fact>
      ) : null}
    </Facts>
  );
}

const EXAMPLES = {
  remote: JSON.stringify(
    { mcpServers: { 'my-server': { url: 'https://mcp.example.com/mcp' } } },
    null,
    2,
  ),
  command: JSON.stringify(
    {
      mcpServers: {
        'my-server': {
          command: 'npx',
          args: ['-y', 'your-mcp-package'],
          env: { API_KEY: '${env:API_KEY}' },
        },
      },
    },
    null,
    2,
  ),
};

export function McpImportStep({
  onAdded,
  onBusyChange,
  initialText = '',
}: {
  onAdded: McpAdded;
  onBusyChange?: (busy: boolean) => void;
  initialText?: string;
}) {
  const t = useT();
  const inputId = useId();
  const [text, setText] = useState(initialText);
  const [preview, setPreview] = useState<McpImportPreviewApi | null>(null);
  // Where each draft runs, as its preview placed it. Saving keeps what the owner saw.
  const [locations, setLocations] = useState<Record<string, McpLocation>>({});
  const [secrets, setSecrets] = useState<Record<string, Record<string, string>>>({});
  const [checking, setChecking] = useState(false);
  const {
    busy: saving,
    error,
    run,
    fail,
    clear,
  } = useAction((cause) => say(t, failure(cause, 'mcpAdd.json.saveFailed')));

  useEffect(() => {
    if (!text.trim()) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setChecking(true);
      void previewMcpImport(text)
        .then((result) => {
          if (cancelled) return;
          setPreview(result);
          setLocations(
            Object.fromEntries(result.drafts.map((draft) => [draft.label, draft.location])),
          );
        })
        .catch((cause: unknown) => {
          if (cancelled) return;
          const wordless = ownWords(cause) === null && !noAnswer(cause);
          fail(wordless ? new Refusal('mcpAdd.json.readFailed') : cause);
        })
        .finally(() => {
          if (!cancelled) setChecking(false);
        });
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [text, fail]);

  function edit(value: string) {
    if (value === text) return;
    setText(value);
    setPreview(null);
    clear();
    setChecking(false);
    setSecrets({});
  }

  const missingSecrets =
    preview?.drafts.flatMap((draft) =>
      draft.secrets
        .filter((secret) => secret.value === NOT_PROVIDED)
        .map((secret) => ({ server: draft.label, name: secret.name })),
    ) ?? [];
  const count = preview?.drafts.length ?? 0;
  const one = count === 1;

  function rejection({ name, reason }: { name: string; reason: string }): string {
    return t('mcpServers.said', { name: shownName(t, name), message: reason });
  }

  async function save() {
    onBusyChange?.(true);
    try {
      const result = await saveMcpImport(text, locations, secrets);
      if (!result.saved.length) {
        if (!result.rejected.length) throw new Refusal('mcpAdd.json.noneAdded');
        throw new Error(result.rejected.map(rejection).join(' '));
      }
      const known = new Set(preview?.rejected.map(rejection));
      onAdded(
        result.saved,
        result.rejected.filter((entry) => !known.has(rejection(entry))),
      );
    } finally {
      onBusyChange?.(false);
    }
  }

  return (
    <div>
      <div className="overflow-hidden rounded-xl border border-gray-200 dark:border-white/10">
        <div className="flex items-center justify-between gap-3 border-b border-gray-200 bg-gray-50 px-3 py-2 dark:border-white/10 dark:bg-white/5">
          <label htmlFor={inputId} className="font-mono text-xs text-gray-600 dark:text-gray-300">
            mcp.json
          </label>
          <div className="flex gap-3 text-xs text-secondary">
            <button
              type="button"
              disabled={saving}
              onClick={() => edit(EXAMPLES.remote)}
              className="hover:text-gray-900 dark:hover:text-gray-100"
            >
              {t('mcpAdd.json.urlExample')}
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => edit(EXAMPLES.command)}
              className="hover:text-gray-900 dark:hover:text-gray-100"
            >
              {t('mcpAdd.json.commandExample')}
            </button>
          </div>
        </div>
        <textarea
          id={inputId}
          aria-label={t('mcpAdd.json.configuration')}
          value={text}
          onChange={(event) => edit(event.target.value)}
          rows={11}
          placeholder={EXAMPLES.remote}
          disabled={saving}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          className="block w-full resize-y bg-transparent p-4 font-mono text-xs leading-6 text-gray-900 max-md:[@media(pointer:coarse)]:text-base outline-none focus:ring-2 focus:ring-inset focus:ring-focus dark:text-gray-100"
        />
      </div>
      <p className="mt-2 text-xs text-secondary">{t('mcpAdd.json.formats')}</p>
      {checking ? (
        <LoadingLine className="mt-3 text-xs">{t('mcpAdd.json.checking')}</LoadingLine>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {error}
        </ErrorText>
      ) : null}
      {preview ? (
        <div className="mt-4">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
            {t(one ? 'mcpAdd.json.foundOne' : 'mcpAdd.json.found', { count })}
          </p>
          {preview.drafts.map((draft) => (
            <div
              key={draft.label}
              className="mt-3 rounded-xl border border-gray-200 p-3 dark:border-white/10"
            >
              <p className="break-words text-sm font-medium text-gray-900 dark:text-gray-100">
                {shownName(t, draft.label)}
              </p>
              <DraftBody draft={draft} />
              {draft.warnings.map((warning) => (
                <p key={warning} className="mt-2 text-xs text-amber-800 dark:text-amber-300">
                  {warning}
                </p>
              ))}
            </div>
          ))}
          {missingSecrets.map(({ server, name }) => (
            <FormField
              key={JSON.stringify([server, name])}
              label={t('mcpAdd.json.valueFor', { server: shownName(t, server), name })}
              className="mt-3"
            >
              <input
                type="password"
                autoComplete="off"
                disabled={saving}
                value={secrets[server]?.[name] ?? ''}
                onChange={(event) =>
                  setSecrets((current) => ({
                    ...current,
                    [server]: { ...current[server], [name]: event.target.value },
                  }))
                }
                className="ui-input w-full"
              />
            </FormField>
          ))}
          {preview.rejected.length ? (
            <Callout role="alert" className="mt-3 text-xs">
              <p className="font-medium">{t('mcpAdd.json.rejected')}</p>
              {/* Trimmed names may repeat. */}
              {preview.rejected.map((entry, index) => (
                <p key={index} className="mt-1 break-words">
                  {rejection(entry)}
                </p>
              ))}
            </Callout>
          ) : null}
          <button
            type="button"
            disabled={
              !preview.drafts.length ||
              missingSecrets.some(({ server, name }) => !secrets[server]?.[name]?.trim())
            }
            aria-disabled={saving}
            aria-busy={saving}
            onClick={() => void run(save)}
            className="ui-button ui-button-primary ui-button-held mt-4"
          >
            {saving
              ? t('mcpAdd.json.adding')
              : t(one ? 'mcpAdd.json.addOne' : 'mcpAdd.json.add', { count })}
          </button>
        </div>
      ) : null}
    </div>
  );
}
