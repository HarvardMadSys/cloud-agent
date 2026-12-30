'use client';

import Link from 'next/link';
import { useRef } from 'react';

import { agoInWords } from '@/components/features/admin/values/words';
import { EmptyState } from '@/components/ui/EmptyState';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useAdminView } from '../adminKept';
import { ActorInWords } from '../audit/ActorInWords';
import { ComingName } from '../audit/ComingName';
import type { RecordNames } from '../audit/recordNames';
import { ReadNotice } from '../ReadNotice';
import { RECENT_RECORDS, RECENT_SAVES, recentSaves } from '../reads/settings';
import { serverHref } from '../serverName';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { hrefIn, listed, type Catalogue, type ServerChoices } from './catalogue';
import { changeInWords, isNameComing, recordedField } from './recorded';
import { RECENT_CHANGE_ROW, RecentChangesSection } from './RecentChangesSection';
import { useRecordedNames } from './useRecordedNames';

/** The settings' own read says so. */
const ignoreDenied = () => {};

export interface RecentChangesProps {
  /** Null until the settings are read, which name what changed. */
  catalogue: Catalogue | null;
  servers: ServerChoices;
  /** Differs once something was saved. */
  revision: number;
}

/** What a server is found by. The record of a lease has no host while its server had none. */
const serverOf = ({ host, allocation_id }: SettingChange) => host ?? allocation_id;

/** One save: the setting that it changed, or how many. */
function Save({
  catalogue,
  servers,
  names: ids,
  changes,
}: {
  catalogue: Catalogue;
  servers: ServerChoices;
  /** For the IDs that a value may be. */
  names: RecordNames;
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
    <li className={RECENT_CHANGE_ROW}>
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
      {by ? (
        <ActorInWords
          by={by}
          room="w-24 sm:w-40"
          className="max-w-40 truncate text-right text-xs leading-5 text-muted"
        />
      ) : (
        <span />
      )}
      <span className="line-clamp-2 min-w-0 text-secondary [overflow-wrap:anywhere]">
        {several ? (
          theFirst(names)
        ) : (
          <Changed words={changeInWords(field, change, ids)} coming={isNameComing(change, ids)} />
        )}
      </span>
      {at ? (
        <Time value={at} className="text-right text-xs leading-5 text-muted">
          {agoInWords(at)}
        </Time>
      ) : null}
    </li>
  );
}

function Changed({
  words: [before, after],
  coming,
}: {
  words: [string, string];
  /** Whether a name in them is. */
  coming: boolean;
}) {
  return coming ? (
    <ComingName coming className="w-32">
      {`${before} to ${after}`}
    </ComingName>
  ) : (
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

/** The newest saves of every setting, the servers' own values included. */
export function RecentChanges({ catalogue, servers, revision }: RecentChangesProps) {
  const view = useAdminView(recentSaves, RECENT_RECORDS, null);
  /** The settings may be read after the changes, which are then not read again for them. */
  const first = useRef<number | null>(null);
  if (catalogue) first.current ??= revision;
  const saved = revision - (first.current ?? revision);
  const { data, error, stale, answered, retry } = useAdminRead(view, saved, ignoreDenied);
  const { names, ...named } = useRecordedNames(data?.changes, servers);
  const saves = savesOf(data?.changes ?? []);
  const rows =
    catalogue &&
    saves.map((changes) => (
      <Save key={changes[0].id} {...{ catalogue, servers, names, changes }} />
    ));
  return (
    <RecentChangesSection loading={!answered || !catalogue}>
      <ReadNotice
        error={error && `Could not read the newest changes: ${error}`}
        stale={stale}
        what="changes"
        onRetry={retry}
        className="pt-3"
      />
      <ReadNotice
        error={
          named.error && `Could not read the names of cloud accounts and SSH keys: ${named.error}`
        }
        label="Retry the names"
        onRetry={named.retry}
        className="pt-3"
      />
      {data && catalogue && !saves.length ? (
        <EmptyState className="pt-3 text-sm">Nothing has been changed.</EmptyState>
      ) : null}
      <ul>{rows}</ul>
    </RecentChangesSection>
  );
}
