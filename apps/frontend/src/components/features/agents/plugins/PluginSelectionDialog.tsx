'use client';

import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import type { AgentPluginInputApi } from '@/lib/api/agents';
import {
  MAX_PLUGINS,
  MAX_PLUGIN_LENGTH,
  MAX_MARKETPLACE_LENGTH,
  marketplacePluginRuntime,
  normalizeNpmPlugin,
  npmPluginIdentity,
  validNpmPlugin,
  validPluginMarketplace,
  validPluginName,
} from '@/lib/pluginConfiguration';
import { ErrorText } from '@/components/ui/ErrorText';

export function PluginSelectionDialog({
  selected,
  onChange,
  onClose,
  blockedReason,
  runtime,
}: {
  selected: AgentPluginInputApi[];
  onChange: (plugins: AgentPluginInputApi[]) => void;
  onClose: () => void;
  blockedReason?: string;
  runtime: string;
}) {
  const t = useT();
  const id = useId();
  const name = useRef<HTMLInputElement>(null);
  const [plugin, setPlugin] = useState('');
  const [marketplace, setMarketplace] = useState('');
  const [error, setError] = useState<string | null>(null);
  const nativeMarketplace = marketplacePluginRuntime(runtime);

  function add(event: React.FormEvent) {
    event.preventDefault();
    if (blockedReason) return;
    const rawName = plugin.trim();
    const input: AgentPluginInputApi = nativeMarketplace
      ? { plugin: rawName, marketplace: marketplace.trim() }
      : { plugin: normalizeNpmPlugin(rawName) };
    if (nativeMarketplace ? !validPluginName(rawName, runtime) : !validNpmPlugin(rawName)) {
      setError(
        t(
          nativeMarketplace
            ? runtime === 'codex'
              ? 'plugins.invalidCodexName'
              : 'plugins.invalidName'
            : 'plugins.invalidPackage',
        ),
      );
      return;
    }
    if (nativeMarketplace && !validPluginMarketplace(input.marketplace ?? '')) {
      setError(t('plugins.invalidMarketplace'));
      return;
    }
    if (
      selected.some((existing) =>
        nativeMarketplace
          ? existing.plugin === input.plugin
          : npmPluginIdentity(existing.plugin) === npmPluginIdentity(input.plugin),
      )
    ) {
      setError(t('plugins.duplicate'));
      return;
    }
    if (
      nativeMarketplace &&
      selected.some(
        (existing) =>
          existing.plugin.split('@')[1] === input.plugin.split('@')[1] &&
          existing.marketplace !== input.marketplace,
      )
    ) {
      setError(t('plugins.sourceConflict'));
      return;
    }
    if (selected.length >= MAX_PLUGINS) {
      setError(t('plugins.limit', { limit: MAX_PLUGINS }));
      return;
    }
    onChange([...selected, input]);
    setPlugin('');
    setMarketplace('');
    setError(null);
    name.current?.focus();
  }

  return (
    <DialogFrame
      title={t('plugins.title')}
      description={t('plugins.description', { runtime })}
      closeLabel={t('plugins.dismiss')}
      onClose={onClose}
      initialFocus="input"
      footer={
        <button type="button" onClick={onClose} className="ui-button ui-button-primary">
          {t('plugins.done')}
        </button>
      }
    >
      {blockedReason ? (
        <ErrorText role="alert" className="mb-4 text-sm">
          {blockedReason}
        </ErrorText>
      ) : null}
      {selected.length ? (
        <ul className="mb-5 space-y-3">
          {selected.map((item) => (
            <li
              key={item.plugin}
              className="flex items-start gap-3 rounded-lg border border-border p-3"
            >
              <div className="min-w-0 flex-1">
                <p className="break-words text-sm font-medium text-foreground">{item.plugin}</p>
                {item.marketplace ? (
                  <p className="mt-1 break-all text-xs text-secondary">{item.marketplace}</p>
                ) : null}
              </div>
              <button
                type="button"
                className="ui-button ui-button-secondary shrink-0"
                aria-label={t('plugins.removeNamed', { name: item.plugin })}
                onClick={() => {
                  onChange(selected.filter((existing) => existing.plugin !== item.plugin));
                  setError(null);
                }}
              >
                {t('plugins.remove')}
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-5 text-sm text-secondary">{t('plugins.empty')}</p>
      )}
      <form onSubmit={add} className="space-y-4">
        <label className="block text-sm font-medium text-foreground" htmlFor={`${id}-plugin`}>
          {t(nativeMarketplace ? 'plugins.plugin' : 'plugins.package')}
          <input
            ref={name}
            id={`${id}-plugin`}
            value={plugin}
            onChange={(event) => setPlugin(event.target.value)}
            placeholder={
              runtime === 'codex'
                ? 'review@my-marketplace'
                : nativeMarketplace
                  ? 'code-review@claude-plugins-official'
                  : '@scope/plugin@1.2.3'
            }
            maxLength={MAX_PLUGIN_LENGTH}
            disabled={!!blockedReason}
            autoComplete="off"
            spellCheck={false}
            className="ui-focus-ring mt-1 w-full rounded-lg border border-border bg-transparent px-3 py-2 text-sm disabled:opacity-50"
          />
          {nativeMarketplace ? null : (
            <span className="mt-1 block text-xs font-normal text-secondary">
              {t('plugins.packageHint')}
            </span>
          )}
        </label>
        {nativeMarketplace ? (
          <label
            className="block text-sm font-medium text-foreground"
            htmlFor={`${id}-marketplace`}
          >
            {t('plugins.marketplace')}
            <input
              id={`${id}-marketplace`}
              value={marketplace}
              onChange={(event) => setMarketplace(event.target.value)}
              placeholder={
                runtime === 'codex'
                  ? 'your-org/codex-plugins'
                  : 'anthropics/claude-plugins-official'
              }
              maxLength={MAX_MARKETPLACE_LENGTH}
              disabled={!!blockedReason}
              autoComplete="off"
              spellCheck={false}
              className="ui-focus-ring mt-1 w-full rounded-lg border border-border bg-transparent px-3 py-2 text-sm disabled:opacity-50"
            />
            <span className="mt-1 block text-xs font-normal text-secondary">
              {t('plugins.marketplaceHint')}
            </span>
          </label>
        ) : null}
        {error ? (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        ) : null}
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={!!blockedReason || selected.length >= MAX_PLUGINS}
            className="ui-button ui-button-secondary"
          >
            {t('plugins.add')}
          </button>
          <p className="text-xs text-secondary">{t('plugins.limit', { limit: MAX_PLUGINS })}</p>
        </div>
      </form>
    </DialogFrame>
  );
}
