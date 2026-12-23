'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { announceModelConnectionsChanged } from '@/components/features/agents/composer/modelConnectionEvents';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import type {
  OperatorModelConnection,
  OperatorModelConnectionList,
} from '@/lib/api/adminOperatorModels';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { say, type Message } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { EmptyState } from '@/components/ui/EmptyState';
import { Callout } from '@/components/ui/Callout';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import { MovingRows } from '@/components/ui/MovingRows';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING } from '@/components/ui/Section';

import { useAgainAfterChange } from '../adminKept';
import { providedConnections } from '../reads/settings';
import { FINE_PRINT } from '../console';
import { ProvidedConnectionCard } from './ProvidedConnectionCard';
import { ProvidedConnectionForm } from './ProvidedConnectionForm';
import { isAccessDenied, providedProblem } from './providedModelsForm';
import { PROVIDED_MODELS_TARGET } from './settingsSearchIndex';
import { useVisited } from './useVisited';
import '@/lib/i18n/dictionaries/providedModels';
import '@/lib/i18n/dictionaries/modelConnections';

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

/** What stands between a saved connection and anyone using it. */
function DeploymentNotices({ list }: { list: OperatorModelConnectionList }) {
  const t = useT();
  return (
    <>
      {list.feature_enabled ? null : (
        <p role="status" className="mt-4 text-sm leading-6 text-secondary">
          {t('adminModels.featureOff')}
        </p>
      )}
      {list.relay_hosts === 0 ? (
        <Callout as="p" role="alert" className="mt-4 text-sm leading-6">
          {t('adminModels.noRelayHosts')}
        </Callout>
      ) : null}
    </>
  );
}

function useProvidedConnections(onAccessDenied?: (cause: unknown) => void) {
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [list, setList] = useState<OperatorModelConnectionList | null>(() =>
    providedConnections.last(account),
  );
  const [loading, setLoading] = useState(true);
  // A key and its values, or the service's words, translated as it is shown.
  const [error, setError] = useState<Message | null>(null);
  const latest = useRef(0);
  const mounted = useMountedRef();

  const load = useCallback(
    async () => {
      const sent = (latest.current += 1);
      const current = () => mounted.current && sent === latest.current;
      setLoading(true);
      try {
        const answer = await providedConnections.read(account);
        if (!current()) return;
        setList(answer);
        setError(null);
      } catch (cause) {
        if (!current()) return;
        if (isAccessDenied(cause)) onAccessDenied?.(cause);
        setError(providedProblem(cause));
      } finally {
        if (current()) setLoading(false);
      }
    },
    // Not `t`: a change of language must not read the list again.
    [account, mounted, onAccessDenied],
  );

  useEffect(() => {
    void load();
  }, [load]);
  useAgainAfterChange(() => void load());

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
 * Connections whose key stays on the control plane and which every admitted account may use. Their
 * models are whatever the provider lists for the key; the oldest enabled one is where new users
 * start.
 */
export default function ProvidedModelsSettings({
  onAccessDenied,
}: {
  onAccessDenied?: (cause: unknown) => void;
}) {
  const { locale, t } = useLocale();
  const { list, loading, error, load, changed, removed } = useProvidedConnections(onAccessDenied);
  const [editing, setEditing] = useState<string | null>(null);

  function saved(connection: OperatorModelConnection | null) {
    setEditing(null);
    if (connection) changed(connection);
  }

  const connections = list?.connections ?? [];
  const edited = connections.find((connection) => connection.id === editing);
  const formOpen = editing === 'new' || edited !== undefined;
  const idle = list !== null && editing === null;
  const featureOff = list?.feature_enabled === false;
  // In the administrator's language, on a Settings page that is English otherwise.
  return (
    <section lang={LOCALE_HTML_LANG[locale]} aria-labelledby={PROVIDED_MODELS_TARGET}>
      <h2
        id={PROVIDED_MODELS_TARGET}
        tabIndex={-1}
        className={`${SECTION_HEADING} focus:outline-none`}
      >
        {t('adminModels.title')}
      </h2>
      <p className={FINE_PRINT}>{t('adminModels.description')}</p>
      {list ? <DeploymentNotices list={list} /> : null}
      {error ? (
        <RetryNotice
          className="mt-4 text-sm"
          message={list ? `${say(t, error)} ${t('adminModels.previousRead')}` : say(t, error)}
          onRetry={() => void load()}
        />
      ) : null}
      {loading && !list ? (
        <LoadingLine className="mt-4 text-sm">{t('common.loading')}</LoadingLine>
      ) : null}
      {idle ? (
        <button
          type="button"
          className="ui-button ui-button-secondary mt-4"
          // The server refuses a new connection while model connections are off.
          disabled={featureOff}
          onClick={() => setEditing('new')}
        >
          {t('adminModels.add')}
        </button>
      ) : null}
      <DisclosingSlot>
        {formOpen ? (
          <ProvidedConnectionForm
            key={editing ?? 'new'}
            connection={edited}
            onSaved={saved}
            onCancel={() => setEditing(null)}
            onAccessDenied={onAccessDenied}
          />
        ) : null}
      </DisclosingSlot>
      {idle && connections.length === 0 ? (
        <EmptyState className="mt-4 text-sm">{t('adminModels.empty')}</EmptyState>
      ) : null}
      <MovingRows
        rows={list && connections.map((connection) => connection.id)}
        className="mt-4 divide-y divide-border/60 border-t border-border empty:hidden"
      >
        {connections.map((connection) => (
          <ProvidedConnectionCard
            key={connection.id}
            connection={connection}
            featureOff={featureOff}
            locked={editing !== null}
            onEdit={() => setEditing(connection.id)}
            onChange={changed}
            onDelete={() => removed(connection.id)}
            onAccessDenied={onAccessDenied}
          />
        ))}
      </MovingRows>
    </section>
  );
}

export function ProvidedModelsPanel({
  selected,
  onAccessDenied,
  children,
}: {
  selected: boolean;
  onAccessDenied?: (cause: unknown) => void;
  children?: ReactNode;
}) {
  const visited = useVisited(selected);
  return (
    <div
      role="tabpanel"
      id="admin-settings-panel-models"
      aria-labelledby="admin-settings-tab-models"
      hidden={!selected}
      tabIndex={0}
    >
      {visited ? <ProvidedModelsSettings onAccessDenied={onAccessDenied} /> : null}
      {children}
    </div>
  );
}
