'use client';

import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import { TabStrip } from '@/components/ui/TabStrip';

import { useState } from 'react';
import { McpImportStep } from './McpImportStep';
import { McpCatalogBrowser } from './McpCatalogBrowser';
import { McpServerIcon } from './McpServerIcon';
import {
  createMcpConnection,
  type CreateMcpConnectionRequest,
  type McpAuthKind,
  type McpConnectionApi,
  type McpTemplateApi,
} from '@/lib/api/mcp';
import { useAction } from '@/lib/useAction';
import { useT } from '@/components/providers';
import { serviceText } from '@/lib/i18n/mcpServiceText';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import '@/lib/i18n/dictionaries/mcpAdd';
import '@/lib/i18n/dictionaries/mcpServers';

const ADD_METHODS = [
  { value: 'servers', label: 'mcpAdd.method.servers' },
  { value: 'directory', label: 'mcpAdd.method.directory' },
  { value: 'json', label: 'mcpAdd.method.json' },
] as const;
type McpAddMode = (typeof ADD_METHODS)[number]['value'];

export function McpAddDialog({
  templates,
  onClose,
  onAdded,
}: {
  templates: McpTemplateApi[];
  onClose: () => void;
  onAdded: (connections: McpConnectionApi[]) => void;
}) {
  const t = useT();
  const [mode, setMode] = useState<McpAddMode>('servers');
  const [selected, setSelected] = useState<McpTemplateApi | null>(null);
  const [authKind, setAuthKind] = useState<McpAuthKind>('oauth');
  const [secret, setSecret] = useState('');
  const { busy, error, run, clear } = useAction((cause) => say(t, failure(cause, 'mcpAdd.failed')));
  /** Another way to add a server is sending one. */
  const [elsewhere, setElsewhere] = useState(false);
  const saving = busy || elsewhere;

  async function connect(template: McpTemplateApi) {
    const connection = await createMcpConnection(connectionRequest(template, authKind, secret));
    setSecret('');
    onAdded([connection]);
  }

  // GitHub's own notes are for one way to sign in, and the steps or the sign-in line say them.
  const notes = selected && selected.name !== 'github' ? selected.notes : [];

  const presetBrowser = (
    <div>
      <div className="grid gap-3 sm:grid-cols-2">
        {templates.map((template) => (
          <button
            key={template.name}
            type="button"
            disabled={saving}
            aria-label={template.label}
            aria-pressed={selected?.name === template.name}
            onClick={() => {
              setSelected(template);
              setAuthKind(template.auth_kind);
              setSecret('');
              clear();
            }}
            className={`rounded-xl border p-4 text-left transition-colors ${selected?.name === template.name ? 'border-gray-800 bg-gray-50 dark:border-gray-300 dark:bg-white/5' : 'border-gray-200 hover:bg-gray-50 dark:border-white/10 dark:hover:bg-white/5'}`}
          >
            <span className="flex items-center gap-3">
              <McpServerIcon name={template.name} label={template.label} />
              <span className="text-sm font-semibold text-gray-900 dark:text-gray-100">
                {template.label}
              </span>
            </span>
            <span className="mt-3 block text-xs leading-5 text-secondary">
              {serviceText(t, template.description)}
            </span>
          </button>
        ))}
      </div>
      {selected ? (
        <div className="mt-5 border-t border-gray-100 pt-4 dark:border-white/10">
          {selected.launch ? (
            <p className="break-all font-mono text-xs text-secondary">
              {[selected.launch.command, ...selected.launch.args].join(' ')}
            </p>
          ) : selected.name !== 'github' ? (
            <p className="break-all text-xs text-secondary">{selected.url}</p>
          ) : null}
          {selected.documentation_url ? (
            <a
              href={selected.documentation_url}
              target="_blank"
              rel="noreferrer"
              className="mt-2 inline-block text-xs text-blue-600 dark:text-blue-400"
            >
              {t('mcpAdd.guide', { name: selected.label })} ↗
            </a>
          ) : null}
          {selected.name === 'github' ? (
            <FormField label={t('mcpAdd.connectWith')} className="mt-3">
              <Select<McpAuthKind>
                disabled={saving}
                value={authKind}
                onValueChange={(next) => {
                  setAuthKind(next);
                  setSecret('');
                  clear();
                }}
                className="ui-input w-full"
                options={[
                  ...(selected.browser_sign_in_available
                    ? [{ value: 'oauth' as const, label: t('mcpAdd.gitHubRecommended') }]
                    : []),
                  { value: 'static', label: t('mcpAdd.personalToken') },
                ]}
              />
            </FormField>
          ) : null}
          {selected.name === 'github' && authKind === 'static' ? (
            <div className="mt-4 rounded-lg bg-gray-50 p-4 text-sm leading-6 text-gray-600 dark:bg-white/5 dark:text-gray-400">
              <p className="font-medium text-gray-900 dark:text-gray-100">
                {t('mcpAdd.steps.title')}
              </p>
              <ol className="mt-2 list-decimal space-y-2 pl-5">
                <li>
                  <a
                    href="https://github.com/settings/personal-access-tokens/new"
                    target="_blank"
                    rel="noreferrer"
                    className="text-blue-600 underline dark:text-blue-400"
                  >
                    {t('mcpAdd.steps.create')} ↗
                  </a>
                  {t('mcpAdd.steps.createThen')}
                </li>
                <li>{t('mcpAdd.steps.access')}</li>
                <li>{t('mcpAdd.steps.paste')}</li>
              </ol>
              <p className="mt-3 text-xs">{t('mcpAdd.steps.approval')}</p>
            </div>
          ) : null}
          {authKind === 'static' ? (
            <FormField label={t('mcpAdd.token')} className="mt-3">
              <input
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={secret}
                onChange={(event) => setSecret(event.target.value)}
                disabled={saving}
                className="ui-input w-full"
              />
            </FormField>
          ) : (
            <p className="mt-3 text-sm text-gray-600 dark:text-gray-400">
              {signInHint(t, selected, authKind)}
            </p>
          )}
          {selected.name === 'github' && !selected.browser_sign_in_available ? (
            <p className="mt-2 text-xs text-secondary">{t('mcpAdd.gitHubUnavailable')}</p>
          ) : null}
          {notes.map((note) => (
            <p key={note} className="mt-2 text-xs text-secondary">
              {serviceText(t, note)}
            </p>
          ))}
          {error ? (
            <ErrorText role="alert" className="mt-3 text-sm">
              {error}
            </ErrorText>
          ) : null}
          <button
            type="button"
            disabled={authKind === 'static' && !secret.trim()}
            aria-disabled={saving}
            aria-busy={saving}
            onClick={() => void run(() => connect(selected))}
            className="ui-button ui-button-primary ui-button-held mt-4"
          >
            {saving
              ? t('mcpServers.state.connecting')
              : selected.name === 'github' && authKind === 'oauth'
                ? t('mcpServers.signInGitHub')
                : t('mcpAdd.connect', { name: selected.label })}
          </button>
        </div>
      ) : null}
    </div>
  );

  return (
    <DialogFrame
      size="2xl"
      title={t('mcpAdd.title')}
      closeLabel={t('mcpServers.close')}
      onClose={onClose}
      busy={saving}
      toolbar={
        <TabStrip
          kind="pressed"
          landmark
          label={t('mcpAdd.methods')}
          items={ADD_METHODS.map((method) => ({ ...method, label: t(method.label) }))}
          current={mode}
          onChange={(next) => {
            setMode(next);
            clear();
          }}
          disabled={saving}
          className="px-6"
        />
      }
    >
      <div className="pt-5">
        <div hidden={mode !== 'json'}>
          <McpImportStep onAdded={onAdded} onBusyChange={setElsewhere} />
        </div>
        {mode === 'servers' ? presetBrowser : null}
        {mode === 'directory' ? (
          <McpCatalogBrowser
            disabled={saving}
            onAdded={onAdded}
            onBusyChange={setElsewhere}
            fallback={presetBrowser}
          />
        ) : null}
      </div>
    </DialogFrame>
  );
}

/** A sandbox preset is a pinned stdio server with no secret. */
function connectionRequest(
  selected: McpTemplateApi,
  authKind: McpAuthKind,
  secret: string,
): CreateMcpConnectionRequest {
  if (selected.location === 'sandbox' && selected.launch) {
    return {
      label: selected.label,
      transport: 'stdio',
      location: 'sandbox',
      launch: { ...selected.launch, env: {} },
      auth_kind: 'none',
      template: selected.name,
    };
  }
  const credential =
    authKind === 'static'
      ? { secret: secret.trim(), header_name: 'Authorization', header_scheme: 'Bearer' }
      : {};
  return {
    label: selected.label,
    transport: selected.transport,
    location: 'remote',
    url: selected.url,
    auth_kind: authKind,
    template: selected.name,
    ...credential,
  };
}

function signInHint(t: Translator, selected: McpTemplateApi, authKind: McpAuthKind): string {
  if (selected.location === 'sandbox') return t('mcpAdd.hint.program');
  if (authKind === 'none') return t('mcpAdd.hint.none', { name: selected.label });
  if (selected.name === 'github') return t('mcpAdd.hint.gitHub');
  return t('mcpAdd.hint.oauth', { name: selected.label });
}
