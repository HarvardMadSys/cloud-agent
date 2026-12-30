'use client';

import Link from 'next/link';
import { useRef } from 'react';

import { agoInWords } from '@/components/features/admin/values/words';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useAdminView } from '../adminKept';
import { describeActorByName } from '../audit/actors';
import { HEAD_LINK } from '../console';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { RECENT_RECORDS, RECENT_SAVES, recentSaves } from '../reads/settings';
import { serverHref } from '../serverName';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { hrefIn, listed, type Catalogue, type ServerChoices } from './catalogue';
import { changeInWords, recordedField } from './recorded';

const ROW =
  'grid min-h-[57px] grid-cols-[minmax(0,1fr)_auto] content-center gap-x-4 gap-y-0.5 border-b border-border/60 py-[9px] text-sm leading-5';
/** The settings' own read says so. */
const ignoreDenied = () => {};

/** Who saved it: a person by name, and access that belongs to nobody as what it is. */
function Actor({ by }: { by: NonNullable<SettingChange['by']> }) {
  const { label, title } = describeActorByName(by, null);
  return <span title={title}>{label}</span>;
}

/** What a server is found by. The record of a lease has no host while its server had none. */
const serverOf = ({ host, allocation_id }: SettingChange) => host ?? allocation_id;

/** One save: the setting that it changed, or how many. */
function Save({
  catalogue,
  servers,
  changes,
}: {
  catalogue: Catalogue;
  servers: ServerChoices;
  /** With one that comes first. */
  changes: SettingChange[];
}) {
  const [change] = changes;
  const { by, at, id } = change;
  const server = changes.every((one) => serverOf(one) === serverOf(change)) && serverOf(change);
  const field = recordedField(catalogue, change);
  const several = changes.length > 1;
  const names = changes.map((one) => recordedField(catalogue, one)?.label ?? one.key);
  const place = [!several && field?.path[0], server && (servers.names.get(server) ?? server)];
  const name = (
    <>
      <span className="font-medium">{several ? `${names.length} settings` : names[0]}</span>{' '}
      <span className="text-muted">{place.filter(Boolean).join(', ')}</span>
    </>
  );
  const href = several
    ? `/admin/audit?entry=${id}`
    : server
      ? `${serverHref(server, change.document === 'lease' ? 'lease' : 'settings')}#${change.key}`
      : field && hrefIn(catalogue, field);
  return (
    <li className={ROW}>
      {href ? (
        <Link
          href={href}
          prefetch={false}
          className="ui-focus-ring min-w-0 justify-self-start rounded-sm hover:underline [overflow-wrap:anywhere]"
        >
          {name}
        </Link>
      ) : (
        <span className="min-w-0 [overflow-wrap:anywhere]">{name}</span>
      )}
      <span className="max-w-40 truncate text-right text-xs leading-5 text-muted">
        {by ? <Actor by={by} /> : null}
      </span>
      <span className="line-clamp-2 min-w-0 text-secondary [overflow-wrap:anywhere]">
        {several ? theFirst(names) : <Changed words={changeInWords(field, change)} />}
      </span>
      {at ? (
        <Time value={at} className="text-right text-xs leading-5 text-muted">
          {agoInWords(at)}
        </Time>
      ) : null}
    </li>
  );
}

function Changed({ words: [before, after] }: { words: [string, string] }) {
  return (
    <>
      <span className="text-muted">{before}</span>
      <span aria-hidden="true" className="mx-1 text-muted">
        →
      </span>
      <span className="sr-only"> to </span>
      {after}
    </>
  );
}

/** "Memory, CPU and 3 more". */
const theFirst = (names: string[]) =>
  listed(names.length > 3 ? [...names.slice(0, 2), `${names.length - 2} more`] : names);

/**
 * The changes by the save that made them, in the order they came. Each document of a save has its
 * own record; what they share is who saved it, and the time to the microsecond.
 */
function savesOf(changes: SettingChange[]): SettingChange[][] {
  const saves = new Map<string, SettingChange[]>();
  for (const change of changes) {
    const save = `${change.at} ${change.by?.actor_id}`;
    saves.set(save, [...(saves.get(save) ?? []), change]);
  }
  return [...saves.values()].slice(0, RECENT_SAVES);
}

const OUTLINE = Array.from({ length: RECENT_SAVES }, (_, index) => (
  <div key={index} className={ROW}>
    <Bone className="my-1 h-3 w-40" />
    <Bone className="my-1 h-3 w-16" />
    <Bone className="my-1 h-3 w-28" />
    <Bone className="my-1 h-3 w-16" />
  </div>
));

/** The newest saves of every setting, the servers' own values included. */
export function RecentChanges({
  catalogue,
  servers,
  revision,
}: {
  /** Null until the settings are read, which name what changed. */
  catalogue: Catalogue | null;
  servers: ServerChoices;
  /** Differs once something was saved. */
  revision: number;
}) {
  const view = useAdminView(recentSaves, RECENT_RECORDS, null);
  /** The settings may be read after the changes, which are then not read again for them. */
  const first = useRef<number | null>(null);
  if (catalogue) first.current ??= revision;
  const saved = revision - (first.current ?? revision);
  const { data, error, stale, answered, retry } = useAdminRead(view, saved, ignoreDenied);
  const saves = savesOf(data?.changes ?? []);
  const rows =
    catalogue &&
    saves.map((changes) => <Save key={changes[0].id} {...{ catalogue, servers, changes }} />);
  return (
    <Section
      title="Recently changed"
      className="mt-9"
      actions={
        <Link href="/admin/audit" className={HEAD_LINK}>
          Audit log
        </Link>
      }
    >
      <div className="-mt-2">
        <Outlined
          name="admin:recent-changes"
          loading={!answered || !catalogue}
          label="Loading the newest changes…"
          outline={OUTLINE}
        >
          <ReadNotice
            error={error && `Could not read the newest changes: ${error}`}
            stale={stale}
            what="changes"
            onRetry={retry}
            className="pt-3"
          />
          {data && catalogue && !saves.length ? (
            <EmptyState className="pt-3 text-sm">Nothing has been changed.</EmptyState>
          ) : null}
          <ul>{rows}</ul>
        </Outlined>
      </div>
    </Section>
  );
}

/** When the settings of one stored document were saved last, and by whom. */
export function LastSaved({
  document,
  revision,
}: {
  document: string;
  /** Differs once something was saved. */
  revision: number;
}) {
  const view = useAdminView(recentSaves, 1, document);
  const { data, error } = useAdminRead(view, revision, ignoreDenied);
  if (!data) return <p>{error ? `Could not read when it was saved last: ${error}` : 'Loading…'}</p>;
  const last = data.changes[0];
  if (!last) return <p>Never saved.</p>;
  return (
    <p>
      Last saved {last.at ? <Time value={last.at} /> : null}{' '}
      {last.by ? (
        <>
          by <Actor by={last.by} />
        </>
      ) : null}
    </p>
  );
}
