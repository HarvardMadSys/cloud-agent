'use client';

import Link from 'next/link';
import { useMemo, type ReactNode } from 'react';

import type { SettingField } from '@/components/features/admin/values/types';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import type { AgentRunnerHost } from '@/lib/api/admin';

import { DETAIL_COLUMN, HEAD_LINK } from '../../console';
import ServerAccess from '../../hosts/ServerAccess';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { Outlined } from '../../outlines';
import { ReadNotice } from '../../ReadNotice';
import type { SettingGroup } from '../../settings/catalogue';
import {
  AT_RULE,
  FoldedGroup,
  Rows,
  SubjectOutline,
  useReveal,
} from '../../settings/SubjectGroups';
import { subjectHref } from '../../settings/subjects';
import { NoNode } from './nodeState';
import type { OneServer, ServerNode } from './oneServer';
import { notInUse, type NodeSettings } from './serverSettings';
import { useServerValues, type ServerValuesState } from './ServerValues';

export function SettingsTab({
  shown,
  server,
  node,
  address,
  pool,
  inventory,
}: {
  /** The other tabs keep their place while one is shown. */
  shown: boolean;
  server: OneServer;
  /** The machine that is shown. */
  node: ServerNode | undefined;
  /** This tab's own address, to copy with the name of a setting. */
  address: string;
  pool: RunnerPool;
  inventory: ServerInventory;
}) {
  const { allocation } = server;
  const { catalog } = inventory;
  const access = allocation && catalog && (
    <ServerAccess
      allocation={allocation}
      allocations={inventory.allocations}
      catalog={catalog}
      connections={inventory.connections}
      onSaved={inventory.keepConnection}
    />
  );
  if (!node && !access) return <NoNode server={server} pool={pool} />;
  return (
    <div className={`${DETAIL_COLUMN} max-w-[46rem]`}>
      {node ? (
        <ServerRows shown={shown} node={node} address={address}>
          {access}
        </ServerRows>
      ) : (
        access
      )}
    </div>
  );
}

/** Why the settings are not on the page, or are from before. */
export function SettingsUnread({ values }: { values: ServerValuesState }) {
  return (
    <ReadNotice
      error={values.failed && `Could not read the settings: ${values.failed}`}
      onRetry={values.retry}
    />
  );
}

function ServerRows({
  shown,
  node: { name, host },
  address,
  children,
}: {
  shown: boolean;
  node: ServerNode;
  address: string;
  /** What stands under the rows, which is drawn once their height is known. */
  children: ReactNode;
}) {
  const values = useServerValues();
  const settings = values.nodes.get(name);
  return (
    <>
      <SettingsUnread values={values} />
      <Outlined
        name="admin:server-settings"
        loading={values.loading}
        label="Loading settings…"
        outline={<SubjectOutline />}
      >
        <div className={DETAIL_COLUMN}>
          {settings ? (
            <NodeRows shown={shown} settings={settings} host={host} address={address} />
          ) : null}
          {children}
        </div>
      </Outlined>
    </>
  );
}

/** `groups` without the settings that `out` names, and without those left empty. */
const without = (groups: SettingGroup[], out: (field: SettingField) => boolean) =>
  groups
    .map(({ title, fields }) => ({ title, fields: fields.filter((field) => !out(field)) }))
    .filter(({ fields }) => fields.length);

function NodeRows({
  shown,
  settings,
  host,
  address,
}: {
  shown: boolean;
  settings: NodeSettings;
  host: AgentRunnerHost;
  address: string;
}) {
  const values = useServerValues();
  const { unfolded, unfold } = values.folds;
  const { savedOf } = values;
  const { own, followed, places } = useMemo(() => {
    const has = (field: SettingField) => savedOf(field).own === true;
    const rows = settings.shared.flatMap(({ fields }) => fields).filter(has);
    // What is saved decides, so that a row stays where it is while it is edited.
    const rest = without(settings.shared, has);
    return {
      own: rows,
      followed: rest,
      places: { groups: [...settings.capacity, { title: '', fields: rows }], advanced: rest },
    };
  }, [settings, savedOf]);
  useReveal(places, { wanted: shown ? values.wanted : null, found: values.found }, values.folds);
  const shared = { settings: values, address };
  return (
    <>
      <NotInUse settings={settings} host={host} values={values} />
      {settings.capacity.map(({ title, fields }) => (
        <Section key={title} title={title}>
          <div className={AT_RULE}>
            <Rows {...shared} fields={fields} />
          </div>
        </Section>
      ))}
      {settings.capacity.length ? null : (
        <p className="text-sm text-secondary">
          Could not read how many turns this server runs at once.
        </p>
      )}
      {own.length ? (
        <Section title="Only on this server">
          <div className={AT_RULE}>
            <Rows {...shared} fields={own} />
          </div>
        </Section>
      ) : null}
      {followed.length ? (
        <Section
          title="Same as every server"
          actions={
            <Link href={subjectHref('sandboxes')} className={HEAD_LINK}>
              Change for every server
            </Link>
          }
        >
          <div className={AT_RULE}>
            {followed.map(({ title, fields }) => (
              <FoldedGroup
                key={title}
                {...shared}
                title={title}
                fields={fields}
                note={
                  <>
                    {fields.length}
                    <span className="sr-only"> {fields.length === 1 ? 'setting' : 'settings'}</span>
                  </>
                }
                open={unfolded.has(title)}
                onOpenChange={(open) => unfold(title, open)}
              />
            ))}
          </div>
        </Section>
      ) : null}
    </>
  );
}

/** Why a server takes nothing up now, by its status. */
const AWAY: Record<string, string> = {
  offline: 'The server is offline.',
  enrolling: 'The server has not connected yet.',
};

/** What is saved and not in use yet, and why. A server says what it uses with its reports. */
function NotInUse({
  settings,
  host,
  values: { saved },
}: {
  settings: NodeSettings;
  host: AgentRunnerHost;
  values: ServerValuesState;
}) {
  const { waiting, unreported } = notInUse(settings, saved, host);
  if (!waiting.length && !unreported.length) return null;
  const away = AWAY[host.status];
  const all = settings.shared.reduce((count, { fields }) => count + fields.length, 0);
  return (
    <div role="status" className="flex flex-col gap-1 text-sm leading-6">
      {waiting.length ? (
        <StatusText tone={away ? 'neutral' : 'info'}>
          Not in use yet: {waiting.join(', ')}.{away ? ` ${away}` : ''}
        </StatusText>
      ) : null}
      {unreported.length ? (
        <p className="text-secondary">
          {unreported.length === all
            ? 'The server has not reported which values it uses.'
            : `The server has not reported what it uses for ${unreported.join(', ')}.`}
        </p>
      ) : null}
    </div>
  );
}
