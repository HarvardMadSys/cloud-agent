'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { announceModelConnectionsChanged } from '@/components/features/agents/composer/modelConnectionEvents';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import {
  listOperatorModelConnections,
  type OperatorModelConnection,
  type OperatorModelConnectionList,
} from '@/lib/api/adminOperatorModels';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { say, type Message } from '@/lib/i18n/translate';

import { ProvidedConnectionCard } from './ProvidedConnectionCard';
import { ProvidedConnectionForm, type SavedConnection } from './ProvidedConnectionForm';
import { isAccessDenied, providedProblem } from './providedModelsForm';
import { PROVIDED_MODELS_TARGET } from './settingsSearchIndex';

/** `list` with one connection replaced, or added when it is new. */
function withConnection(
  list: OperatorModelConnectionList,
  connection: OperatorModelConnection,
): OperatorModelConnectionList {
  const exists = list.connections.some((item) => item.id === connection.id);
  return {
    ...list,
    connections: exists
      ? list.connections.map((item) => (item.id === connection.id ? connection : item))
      : [...list.connections, connection],
  };
}

/**
 * What stands between a saved connection and anyone using it: model
 * connections switched off for the deployment, or no server that reaches the
 * model relay.
 */
function DeploymentNotices({ list }: { list: OperatorModelConnectionList }) {
  const t = useT();
  return (
    <>
      {list.feature_enabled ? null : (
        <p role="status" className="mt-4 rounded-xl bg-surface-muted p-3 text-sm leading-6">
          {t('adminModels.featureOff')}
        </p>
      )}
      {list.relay_hosts === 0 ? (
        <p
          role="alert"
          className="mt-4 rounded-xl border border-status-warning/40 p-3 text-sm leading-6 text-status-warning"
        >
          {t('adminModels.noRelayHosts')}
        </p>
      ) : null}
    </>
  );
}

/** What went wrong reading or changing the list; Retry is offered while there is no list. */
function LoadProblem({ error, onRetry }: { error: Message; onRetry?: () => void }) {
  const t = useT();
  return (
    <div role="alert" className="mt-4 flex flex-wrap items-center gap-3 text-sm">
      <span className="text-status-error">{say(t, error)}</span>
      {onRetry ? (
        <button type="button" className="ui-button ui-button-secondary min-h-11" onClick={onRetry}>
          {t('common.retry')}
        </button>
      ) : null}
    </div>
  );
}

/** The provided connections as the server holds them, and how the page changes its copy. */
function useProvidedConnections(onAccessDenied?: (cause: unknown) => void) {
  const [list, setList] = useState<OperatorModelConnectionList | null>(null);
  const [loading, setLoading] = useState(true);
  // A key and its values, or the service's words, translated as it is shown.
  const [error, setError] = useState<Message | null>(null);
  const request = useRef(0);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      const current = ++request.current;
      const stale = () => Boolean(signal?.aborted) || current !== request.current;
      setLoading(true);
      try {
        const answer = await listOperatorModelConnections(signal);
        if (stale()) return;
        setList(answer);
        setError(null);
      } catch (cause) {
        if (stale()) return;
        if (isAccessDenied(cause)) onAccessDenied?.(cause);
        setError(providedProblem(cause));
      } finally {
        if (!stale()) setLoading(false);
      }
    },
    // Not `t`: a change of language re-renders the section from what it
    // holds. Reading the list again sent a second request, aborting one still
    // on its way, and left an error in the old language until it answered.
    [onAccessDenied],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  /** A connection as the server answered it; composers in this browser read it again. */
  const changed = useCallback((connection: OperatorModelConnection) => {
    setList((current) => (current ? withConnection(current, connection) : current));
    announceModelConnectionsChanged();
  }, []);

  const removed = useCallback((id: string) => {
    setList((current) =>
      current
        ? { ...current, connections: current.connections.filter((item) => item.id !== id) }
        : current,
    );
    announceModelConnectionsChanged();
  }, []);

  return { list, loading, error, load, changed, removed };
}

/**
 * Models this deployment provides: connections whose key stays on the control
 * plane and which every admitted account may use with no setup. An
 * administrator adds one with a name, a Base URL and a key (saved disabled),
 * and enables it; its models are whatever the provider lists for the key,
 * and the oldest enabled one is where new users start.
 */
export default function ProvidedModelsSettings({
  onAccessDenied,
}: {
  onAccessDenied?: (cause: unknown) => void;
}) {
  const { locale, t } = useLocale();
  const { list, loading, error, load, changed, removed } = useProvidedConnections(onAccessDenied);
  const [editing, setEditing] = useState<string | null>(null);

  function saved(result: SavedConnection | null) {
    setEditing(null);
    if (result) changed(result.connection);
  }

  /** Open the form for a new connection (`'new'`) or an existing one. */
  function edit(target: string) {
    setEditing(target);
  }

  const connections = list?.connections ?? [];
  const edited = connections.find((connection) => connection.id === editing);
  const formOpen = editing === 'new' || edited !== undefined;
  // Loaded, with no form open: a connection can be added, and an empty list says so.
  const idle = list !== null && editing === null;
  const featureOff = list?.feature_enabled === false;
  // In the administrator's language, on a Settings page that is English otherwise.
  return (
    <section
      lang={LOCALE_HTML_LANG[locale]}
      aria-labelledby={PROVIDED_MODELS_TARGET}
      className="ui-card mt-6 p-4 sm:p-6"
    >
      <h2
        id={PROVIDED_MODELS_TARGET}
        tabIndex={-1}
        className="text-lg font-semibold text-foreground focus:outline-none"
      >
        {t('adminModels.title')}
      </h2>
      <p className="mt-1 max-w-3xl text-sm leading-6 text-secondary">
        {t('adminModels.description')}
      </p>
      {list ? <DeploymentNotices list={list} /> : null}
      {error ? <LoadProblem error={error} onRetry={list ? undefined : () => void load()} /> : null}
      <div role="status" aria-live="polite">
        {loading && !list ? <p className="mt-4 text-sm text-muted">{t('common.loading')}</p> : null}
      </div>
      {idle ? (
        <button
          type="button"
          className="ui-button ui-button-secondary mt-4 min-h-11"
          // The server refuses a new connection while model connections are off.
          disabled={featureOff}
          onClick={() => edit('new')}
        >
          {t('adminModels.add')}
        </button>
      ) : null}
      {formOpen ? (
        <ProvidedConnectionForm
          key={editing ?? 'new'}
          connection={edited}
          onSaved={saved}
          onCancel={() => setEditing(null)}
          onAccessDenied={onAccessDenied}
        />
      ) : null}
      {idle && connections.length === 0 ? (
        <p className="mt-4 text-sm text-secondary">{t('adminModels.empty')}</p>
      ) : null}
      <div className="mt-4 space-y-3">
        {connections.map((connection) => (
          <ProvidedConnectionCard
            key={connection.id}
            connection={connection}
            featureOff={featureOff}
            locked={editing !== null}
            onEdit={() => edit(connection.id)}
            onChange={changed}
            onDelete={() => removed(connection.id)}
            onAccessDenied={onAccessDenied}
          />
        ))}
      </div>
    </section>
  );
}

/**
 * The Models tab's panel. The section is mounted on the tab's first visit and
 * kept afterwards, so switching tabs asks nothing again and loses no edit.
 * `children` follow it: the settings this tab hosts, always mounted.
 */
export function ProvidedModelsPanel({
  selected,
  onAccessDenied,
  children,
}: {
  selected: boolean;
  onAccessDenied?: (cause: unknown) => void;
  children?: ReactNode;
}) {
  const [visited, setVisited] = useState(selected);
  useEffect(() => {
    if (selected) setVisited(true);
  }, [selected]);
  return (
    <div
      role="tabpanel"
      id="admin-settings-panel-models"
      aria-labelledby="admin-settings-tab-models"
      hidden={!selected}
      tabIndex={0}
    >
      {visited || selected ? <ProvidedModelsSettings onAccessDenied={onAccessDenied} /> : null}
      {children}
    </div>
  );
}
