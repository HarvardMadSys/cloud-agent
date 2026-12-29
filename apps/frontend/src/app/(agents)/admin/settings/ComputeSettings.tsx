'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';

import { useAgainAfterChange } from '../adminKept';
import { computeConnections, computeProviders, computeServers } from '../reads/servers';
import CloudLabAutoscaling from '../hosts/CloudLabAutoscaling';
import ComputeSetup from '../hosts/ComputeSetup';
import SavedConnections from '../hosts/SavedConnections';
import { accessDenied } from '../shared';
import { Notice } from '../console';
import ChameleonSettings from './ChameleonSettings';
import CloudLabSettings from './CloudLabSettings';
import { SETTING_GROUP } from './settingRows';
import SshKeySetting from './SshKeySetting';
import { useVisited } from './useVisited';
import { ACCOUNTS_SECTION, SETUP_SECTION, SSH_KEY_SECTION } from '../hosts/ComputeCredentials';

interface ServerSetupData {
  catalog: ComputeCatalog | null;
  connections: ComputeConnection[];
  activeHost: string | null;
}

function useServerSetupData(visited: boolean, onAccessDenied: (cause: unknown) => void) {
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [data, setData] = useState<ServerSetupData>(() => ({
    catalog: computeProviders.last(account),
    connections: computeConnections.last(account)?.connections ?? [],
    activeHost: computeServers.last(account)?.active_host ?? null,
  }));
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    const [providers, connections, servers] = await Promise.allSettled([
      computeProviders.read(account),
      computeConnections.read(account),
      computeServers.read(account),
    ]);
    if (current !== generation.current) return;
    const refused = [providers, connections, servers].find(
      (result) => result.status === 'rejected' && accessDenied(result.reason),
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
  }, [account, onAccessDenied]);
  useEffect(() => {
    if (visited) void reload();
  }, [visited, reload]);
  useAgainAfterChange(() => void reload(), visited);
  return { ...data, error, reload };
}

const SETUP_ABOUT =
  'Servers connect to this node, which serves the site and runs its control plane. Setup signs in to it over SSH and creates the Host environment and the tunnel credentials. Servers cannot run sandboxes before it is done.';

/** One section of the tab. Links land on its frame. */
function ComputeSection({
  id,
  title,
  label,
  about,
  children,
}: {
  id: string;
  title?: string;
  /** The section's name, when the content brings its own heading. */
  label?: string;
  /** What the (i) beside the title opens. */
  about?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Section
      frameId={id}
      title={title}
      label={label}
      about={about}
      className={`${SETTING_GROUP} scroll-mt-6`}
    >
      <div className="space-y-4">{children}</div>
    </Section>
  );
}

/**
 * Everything servers need, set up in one place; Admin → Servers adds servers from it and never sets
 * it up itself.
 */
export default function ComputeSettings({
  selected,
  hosted,
  onAccessDenied,
}: {
  selected: boolean;
  /** The application settings this tab hosts. */
  hosted: ReactNode;
  onAccessDenied: (cause: unknown) => void;
}) {
  const visited = useVisited(selected);
  const adding = useSearchParams().get('add');
  const { catalog, connections, activeHost, error, reload } = useServerSetupData(
    visited,
    onAccessDenied,
  );
  const sshKeys = connections.filter((connection) => connection.provider_id === 'existing_ssh');
  const [setupSaved, setSetupSaved] = useState(false);
  // Server setup can add a key and then use it, so the account list reads both again: it shows the
  // key and stops offering Remove for it.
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
  return (
    <>
      {visited && (
        <>
          <Notice error className="my-3">
            {error}
          </Notice>
          <ComputeSection
            id={SSH_KEY_SECTION}
            title="SSH key"
            about="Every new server and this node sign in with this one key. Servers already added keep theirs."
          >
            {catalog ? (
              <SshKeySetting
                current={catalog.ssh_connection_id ?? null}
                keys={sshKeys}
                onSaved={accountsChanged}
              />
            ) : (
              <LoadingLine>Loading SSH keys…</LoadingLine>
            )}
          </ComputeSection>
          <ComputeSection id={SETUP_SECTION} title="Server setup" about={SETUP_ABOUT}>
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
              <p role="status" className="text-sm text-secondary">
                Server setup is saved. Add servers under{' '}
                <Link href="/admin/servers" className="underline underline-offset-2">
                  Admin → Servers
                </Link>
                .
              </p>
            )}
          </ComputeSection>
          <ComputeSection id={ACCOUNTS_SECTION}>
            {catalog ? (
              <SavedConnections
                catalog={catalog}
                adding={adding}
                revision={accountsRevision}
                onChanged={() => void reload()}
              />
            ) : (
              <LoadingLine>Loading accounts and SSH keys…</LoadingLine>
            )}
          </ComputeSection>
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
            <ComputeSection id="compute-setting-autoscaling" label="Auto-scaling">
              <CloudLabAutoscaling
                catalog={catalog}
                connections={connections}
                activeHost={activeHost}
              />
            </ComputeSection>
          )}
        </>
      )}
    </>
  );
}
