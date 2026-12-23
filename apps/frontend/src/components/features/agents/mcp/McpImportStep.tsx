'use client';

import { useEffect, useId, useRef, useState } from 'react';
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
import { failureText } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Callout } from '@/components/ui/Callout';

/** A blank name shows as its card does once added. */
function shownName(name: string): string {
  return name || 'MCP server';
}

function DraftBody({ draft }: { draft: McpImportDraftApi }) {
  return (
    <Facts look="inline" className="mt-2 flex-col text-xs">
      <Fact label={draft.argv.length ? 'Command' : 'Address'}>
        <span className="font-mono">
          {draft.argv.length ? draft.argv.join(' ') : (draft.url ?? 'none')}
        </span>
      </Fact>
      {draft.env_names.length ? (
        <Fact label="Environment">{draft.env_names.join(', ')}</Fact>
      ) : null}
      {draft.headers.length ? <Fact label="Headers">{draft.headers.join(', ')}</Fact> : null}
      {draft.secrets.map((secret) => (
        <Fact key={`${secret.target}:${secret.name}`} label="Secret">
          <span className="font-mono">
            {secret.name} → {secret.target} = {secret.value}
          </span>
        </Fact>
      ))}
      {draft.paths.length ? <Fact label="Paths">{draft.paths.join(', ')}</Fact> : null}
      {draft.package ? (
        <Fact label="Package">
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
  onAdded: (connections: McpConnectionApi[]) => void;
  onBusyChange?: (busy: boolean) => void;
  initialText?: string;
}) {
  const inputId = useId();
  const submission = useRef(false);
  const [text, setText] = useState(initialText);
  const [preview, setPreview] = useState<McpImportPreviewApi | null>(null);
  // Where each draft runs, as its preview placed it. Saving keeps what the owner saw.
  const [locations, setLocations] = useState<Record<string, McpLocation>>({});
  const [secrets, setSecrets] = useState<Record<string, Record<string, string>>>({});
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
          if (!cancelled) setError(failureText(cause, 'Could not read this configuration.'));
        })
        .finally(() => {
          if (!cancelled) setChecking(false);
        });
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [text]);

  function edit(value: string) {
    if (value === text) return;
    setText(value);
    setPreview(null);
    setError(null);
    setChecking(false);
    setSecrets({});
  }

  const missingSecrets =
    preview?.drafts.flatMap((draft) =>
      draft.secrets
        .filter((secret) => secret.value === '(not provided)')
        .map((secret) => ({ server: draft.label, name: secret.name })),
    ) ?? [];

  async function save() {
    if (!preview?.drafts.length || submission.current) return;
    submission.current = true;
    setSaving(true);
    onBusyChange?.(true);
    setError(null);
    try {
      const result = await saveMcpImport(text, locations, secrets);
      if (!result.saved.length) {
        setError(
          result.rejected.map((entry) => `${shownName(entry.name)}: ${entry.reason}`).join(' ') ||
            'No servers were added.',
        );
        return;
      }
      onAdded(result.saved);
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not save this configuration.'));
    } finally {
      submission.current = false;
      setSaving(false);
      onBusyChange?.(false);
    }
  }

  return (
    <div>
      <p className="text-sm text-gray-600 dark:text-gray-400">
        {initialText ? (
          'Review the configuration below. You can edit it before adding the server.'
        ) : (
          <>
            Paste your <code className="text-xs">mcpServers</code> configuration to connect your
            tools and data. You can add several servers at once.
          </>
        )}
      </p>
      <div className="mt-4 overflow-hidden rounded-xl border border-gray-200 dark:border-white/10">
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
              URL example
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => edit(EXAMPLES.command)}
              className="hover:text-gray-900 dark:hover:text-gray-100"
            >
              Command example
            </button>
          </div>
        </div>
        <textarea
          id={inputId}
          aria-label="MCP configuration"
          value={text}
          onChange={(event) => edit(event.target.value)}
          rows={11}
          placeholder={EXAMPLES.remote}
          disabled={saving}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          className="block w-full resize-y bg-transparent p-4 font-mono text-xs leading-6 text-gray-900 outline-none focus:ring-2 focus:ring-inset focus:ring-focus dark:text-gray-100"
        />
      </div>
      <p className="mt-2 text-xs text-secondary">
        Supports JSON and TOML configurations. Adding servers keeps your existing connections.
      </p>
      {checking ? (
        <LoadingLine className="mt-3 text-xs">Checking configuration…</LoadingLine>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {error}
        </ErrorText>
      ) : null}
      {preview ? (
        <div className="mt-4">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
            {preview.drafts.length} {preview.drafts.length === 1 ? 'server' : 'servers'} found
          </p>
          {preview.drafts.map((draft) => (
            <div
              key={draft.label}
              className="mt-3 rounded-xl border border-gray-200 p-3 dark:border-white/10"
            >
              <p className="break-words text-sm font-medium text-gray-900 dark:text-gray-100">
                {shownName(draft.label)}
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
              label={`${shownName(server)} · Value for ${name}`}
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
              <p className="font-medium">These entries will not be added</p>
              {/* Trimmed names may repeat. */}
              {preview.rejected.map((entry, index) => (
                <p key={index} className="mt-1 break-words">
                  {shownName(entry.name)}: {entry.reason}
                </p>
              ))}
            </Callout>
          ) : null}
          <button
            type="button"
            disabled={
              saving ||
              !preview.drafts.length ||
              missingSecrets.some(({ server, name }) => !secrets[server]?.[name]?.trim())
            }
            onClick={() => void save()}
            className="ui-button ui-button-primary mt-4"
          >
            {saving
              ? 'Adding servers…'
              : `Add ${preview.drafts.length} ${preview.drafts.length === 1 ? 'server' : 'servers'}`}
          </button>
        </div>
      ) : null}
    </div>
  );
}
