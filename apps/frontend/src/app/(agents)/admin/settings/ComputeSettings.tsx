'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { buttonClass } from '@/components/ui/Button';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';

import { useAgainAfterChange } from '../adminKept';
import { computeConnections, computeProviders, computeServers } from '../reads/servers';
import CloudLabAutoscaling from '../hosts/CloudLabAutoscaling';
import { accessDenied } from '../shared';
import { EMPTY_VALUE, Notice } from '../console';
import { useKeepsWayBack } from '../servers/add/fromAddServer';
import ChameleonSettings from './ChameleonSettings';
import CloudLabSettings from './CloudLabSettings';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from './servers/addresses';
import { SETTING_GROUP, SETTING_LABEL, SETTING_ROW } from './settingRows';
import type { Addressed } from './settingsInForms';
import SshKeySetting from './SshKeySetting';
import { AddressedSetting } from './useAddressedControl';
import { useVisited } from './useVisited';
import { SSH_KEY_SECTION } from '../hosts/ComputeCredentials';

/** The rows' own ids, where links from elsewhere land. */
const ACCOUNTS_SECTION = 'compute-setting-accounts';
const KEYS_SECTION = 'compute-setting-keys';
const SETUP_SECTION = 'compute-setting-setup';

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

/** What stands on a page of its own: how much of it there is, and the way there. */
function PageRow({
  id,
  label,
  href,
  children,
}: {
  id: string;
  label: string;
  href: string;
  /** Nothing until it is read. */
  children: ReactNode;
}) {
  const keepWayBack = useKeepsWayBack();
  return (
    <div id={id} className={`${SETTING_ROW} scroll-mt-6`}>
      <span className={SETTING_LABEL}>{label}</span>
      <div className="flex min-h-8 items-center justify-between gap-4 text-sm leading-6">
        <span className="min-w-0 break-words text-foreground">{children}</span>
        <Link
          href={keepWayBack(href)}
          aria-label={`Manage ${label}`}
          className={buttonClass('secondary', 'sm')}
        >
          Manage
        </Link>
      </div>
    </div>
  );
}

const names = (items: { name: string }[]) =>
  items.map(({ name }) => name).join(', ') || <span className={EMPTY_VALUE}>None</span>;

/** The accounts, keys and setups that new servers are made with. */
function NewServers({ catalog, connections }: Pick<ServerSetupData, 'catalog' | 'connections'>) {
  const setups = catalog?.deployment_profiles.length ?? 0;
  const ssh = (connection: ComputeConnection) => connection.provider_id === 'existing_ssh';
  return (
    <ComputeSection title="New servers">
      <div>
        <PageRow id={ACCOUNTS_SECTION} label="Cloud accounts" href={CLOUD_ACCOUNTS}>
          {catalog && names(connections.filter((connection) => !ssh(connection)))}
        </PageRow>
        <PageRow id={KEYS_SECTION} label="SSH keys" href={SSH_KEYS}>
          {catalog && names(connections.filter(ssh))}
        </PageRow>
        <PageRow id={SETUP_SECTION} label="Server setup" href={SERVER_SETUP}>
          {catalog &&
            (setups ? `${setups} prepared` : <StatusText tone="warning">Not prepared</StatusText>)}
        </PageRow>
      </div>
    </ComputeSection>
  );
}

/** One section. Links land on its frame. */
function ComputeSection({
  id,
  title,
  label,
  about,
  children,
}: {
  id?: string;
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

export interface ComputeSettingsProps {
  /** The subject on screen, or null for another one. */
  subject: 'servers' | 'auto-scaling' | null;
  /** The setting that a link led to, which one of the forms may have. */
  addressed?: Addressed | null;
  onAccessDenied: (cause: unknown) => void;
}

/**
 * What today's forms save of the servers and of their auto-scaling, each with an Edit of its own,
 * until the subjects hold it in rows. Mounted for both, so that a move between the subjects keeps
 * what is being edited.
 */
export default function ComputeSettings({
  subject,
  addressed = null,
  onAccessDenied,
}: ComputeSettingsProps) {
  const visited = useVisited(subject !== null);
  const { catalog, connections, activeHost, error, reload } = useServerSetupData(
    visited,
    onAccessDenied,
  );
  const sshKeys = connections.filter((connection) => connection.provider_id === 'existing_ssh');
  // A link from Admin → Servers names a section; it is drawn only once read.
  const loaded = catalog !== null;
  useEffect(() => {
    if (!loaded || !subject) return;
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView?.({ block: 'start' });
  }, [loaded, subject]);
  if (!visited) return null;
  return (
    <AddressedSetting.Provider value={subject && addressed}>
      <div hidden={subject === null} className={SETTING_GROUP}>
        <Notice error className="my-3">
          {error}
        </Notice>
        <div hidden={subject !== 'servers'}>
          <ComputeSection
            id={SSH_KEY_SECTION}
            title="SSH key"
            about="Every new server and this node sign in with this one key. Servers already added keep theirs."
          >
            {catalog ? (
              <SshKeySetting
                current={catalog.ssh_connection_id ?? null}
                keys={sshKeys}
                onSaved={() => void reload()}
              />
            ) : (
              <LoadingLine>Loading SSH keys…</LoadingLine>
            )}
          </ComputeSection>
          <NewServers catalog={catalog} connections={connections} />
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
        </div>
        <div hidden={subject !== 'auto-scaling'}>
          {catalog ? (
            <ComputeSection id="compute-setting-autoscaling" label="Auto-scaling">
              <CloudLabAutoscaling
                catalog={catalog}
                connections={connections}
                activeHost={activeHost}
              />
            </ComputeSection>
          ) : (
            <LoadingLine>Loading auto-scaling…</LoadingLine>
          )}
        </div>
      </div>
    </AddressedSetting.Provider>
  );
}
