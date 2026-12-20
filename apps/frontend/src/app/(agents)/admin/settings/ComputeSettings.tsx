'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import {
  getComputeConnections,
  getComputeProviders,
  getComputeServers,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import CloudLabAutoscaling from '../hosts/CloudLabAutoscaling';
import ComputeSetup from '../hosts/ComputeSetup';
import SavedConnections from '../hosts/SavedConnections';
import { ErrorNotice } from '../hosts/compute-ui';
import ChameleonSettings from './ChameleonSettings';
import CloudLabSettings from './CloudLabSettings';
import SshKeySetting from './SshKeySetting';
import { ACCOUNTS_SECTION, SETUP_SECTION, SSH_KEY_SECTION } from '../hosts/ComputeCredentials';

interface ServerSetupData {
  catalog: ComputeCatalog | null;
  connections: ComputeConnection[];
  activeHost: string | null;
}

const denied = (cause: unknown) =>
  cause instanceof APIError && [401, 403].includes(cause.statusCode ?? 0);

/** What every section of the tab chooses from, read once it is first shown. */
function useServerSetupData(visited: boolean, onAccessDenied: (cause: unknown) => void) {
  const [data, setData] = useState<ServerSetupData>({
    catalog: null,
    connections: [],
    activeHost: null,
  });
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    const [providers, connections, servers] = await Promise.allSettled([
      getComputeProviders(),
      getComputeConnections(),
      getComputeServers(),
    ]);
    if (current !== generation.current) return;
    const refused = [providers, connections, servers].find(
      (result) => result.status === 'rejected' && denied(result.reason),
    );
    if (refused?.status === 'rejected') {
      onAccessDenied(refused.reason);
      return;
    }
    setData((before) => ({
      catalog: providers.status === 'fulfilled' ? providers.value : before.catalog,
      connections:
        connections.status === 'fulfilled' ? connections.value.connections : before.connections,
      activeHost: servers.status === 'fulfilled' ? servers.value.active_host : before.activeHost,
    }));
    const failed = [providers, connections].find((result) => result.status === 'rejected');
    setError(failed?.status === 'rejected' ? getErrorMessage(failed.reason) : null);
  }, [onAccessDenied]);
  useEffect(() => {
    if (visited) void reload();
  }, [visited, reload]);
  return { ...data, error, reload };
}

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title?: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-label={title} className="ui-card mt-6 scroll-mt-6 space-y-4 p-4 sm:p-6">
      {title && (
        <div>
          <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-50">{title}</h2>
          {description && (
            <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">{description}</p>
          )}
        </div>
      )}
      {children}
    </section>
  );
}

/**
 * Settings' Compute tab: everything servers need, set up in one place. The one
 * SSH key every machine signs in with, Server setup, the cloud accounts and SSH
 * keys, the compute services, CloudLab's and Chameleon's defaults and
 * auto-scaling are all here; Admin → Servers adds servers from them and never
 * sets them up itself.
 */
export default function ComputeSettings({
  selected,
  hosted,
  onAccessDenied,
}: {
  selected: boolean;
  /** The application settings this tab hosts: the compute services. */
  hosted: ReactNode;
  onAccessDenied: (cause: unknown) => void;
}) {
  // Read only once the tab is shown, and kept while another tab is.
  const [visited, setVisited] = useState(selected);
  useEffect(() => {
    if (selected) setVisited(true);
  }, [selected]);
  const adding = useSearchParams().get('add');
  const { catalog, connections, activeHost, error, reload } = useServerSetupData(
    visited,
    onAccessDenied,
  );
  const sshKeys = connections.filter((connection) => connection.provider_id === 'existing_ssh');
  const [setupSaved, setSetupSaved] = useState(false);
  // Server setup can add a key and then use it. The account list reads both
  // again, so it shows the key and stops offering Remove for it, which the
  // control plane refuses too.
  const [accountsRevision, setAccountsRevision] = useState(0);
  const accountsChanged = () => {
    setAccountsRevision((current) => current + 1);
    void reload();
  };
  // A link from Admin → Servers names a section; it is drawn only once read.
  const loaded = catalog !== null;
  useEffect(() => {
    if (!loaded || !selected) return;
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView?.({ block: 'start' });
  }, [loaded, selected]);
  // The tab's heading says what is set up here, and that Servers adds each server.
  return (
    <>
      {visited && (
        <>
          <ErrorNotice error={error} />
          <Section
            id={SSH_KEY_SECTION}
            title="SSH key"
            description="The one key every server and this node sign in with: CloudLab, Chameleon and auto-scaled servers, existing SSH servers and Server setup. Servers already added keep their key."
          >
            {catalog ? (
              <SshKeySetting
                current={catalog.ssh_connection_id ?? null}
                keys={sshKeys}
                onSaved={accountsChanged}
              />
            ) : (
              <p className="text-sm text-gray-500 dark:text-gray-400">Loading SSH keys…</p>
            )}
          </Section>
          <Section
            id={SETUP_SECTION}
            title="Server setup"
            description="How servers connect to this node: its SSH account, the sandbox network and the tunnels. Required before any server can run sandboxes."
          >
            <ComputeSetup
              catalog={catalog}
              connections={connections}
              onConnectionSaved={accountsChanged}
              onSaved={() => {
                setSetupSaved(true);
                accountsChanged();
              }}
            />
            {setupSaved && (
              <p role="status" className="text-sm text-gray-600 dark:text-gray-300">
                Server setup is saved. Add servers under{' '}
                <Link href="/admin/hosts" className="underline underline-offset-2">
                  Admin → Servers
                </Link>
                .
              </p>
            )}
          </Section>
          <Section id={ACCOUNTS_SECTION}>
            {catalog ? (
              <SavedConnections
                catalog={catalog}
                adding={adding}
                revision={accountsRevision}
                onChanged={() => void reload()}
              />
            ) : (
              <p className="text-sm text-gray-500 dark:text-gray-400">
                Loading accounts and SSH keys…
              </p>
            )}
          </Section>
        </>
      )}
      {hosted}
      {visited && (
        <>
          <CloudLabSettings onAccessDenied={onAccessDenied} onSaved={() => void reload()} />
          <ChameleonSettings
            onAccessDenied={onAccessDenied}
            onSaved={() => void reload()}
            maxDuration={
              catalog?.providers
                .find((provider) => provider.id === 'chameleon')
                ?.fields.find((field) => field.key === 'duration')?.max
            }
          />
          {catalog && (
            <Section
              id="compute-setting-autoscaling"
              title="Auto-scaling"
              description="Grow and shrink a pool of cloud servers with demand, using a verified account from Accounts & SSH keys and the SSH key above."
            >
              <CloudLabAutoscaling
                catalog={catalog}
                connections={connections}
                activeHost={activeHost}
              />
            </Section>
          )}
        </>
      )}
    </>
  );
}
