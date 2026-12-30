'use client';

import Link from 'next/link';
import { useRef } from 'react';

import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { agoInWords, idOf, valueInWords } from '@/components/features/admin/values/words';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useAdminView } from '../adminKept';
import { describeActorByName } from '../audit/actors';
import { HEAD_LINK } from '../console';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { RECENT_SAVES, recentSaves } from '../reads/settings';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { hrefIn, valueFrom, type Catalogue, type ServerChoices } from './catalogue';

const ROW =
  'grid min-h-[57px] grid-cols-[minmax(0,1fr)_auto] content-center gap-x-4 gap-y-0.5 border-b border-border/60 py-[9px] text-sm leading-5';
/** The settings' own read says so. */
const ignoreDenied = () => {};

/** The setting a record is about. One server's own value is of a setting that every server has. */
function fieldOf({ published }: Catalogue, { document, key }: SettingChange) {
  const place = document === 'server' ? 'servers' : document;
  return published.find((field) => field.document === place && field.key === key);
}

/** A recorded value in words. A record may hold what this release does not know. */
function inWords(
  catalogue: Catalogue,
  field: SettingField | undefined,
  value: SettingChange['value'],
  isServer: boolean,
): string {
  if (value === null) {
    if (isServer) return 'As every server';
    return field ? valueInWords(field, field.default) : 'Not set';
  }
  const definition = field && catalogue.definitions.get(idOf(field));
  if (!definition) return String(value);
  const read: SettingValue = valueFrom(definition, value);
  return valueInWords(field, read);
}

function wordsOf(catalogue: Catalogue, change: SettingChange): [string, string] {
  const { previous, value, secret, final } = change;
  if (secret)
    return [previous ? 'Set' : 'Not set', value ? (previous ? 'Replaced' : 'Set') : 'Removed'];
  const field = fieldOf(catalogue, change);
  const isServer = change.document === 'server';
  const before =
    previous === null && final ? 'Not recorded' : inWords(catalogue, field, previous, isServer);
  return [before, inWords(catalogue, field, value, isServer)];
}

/** Who saved it: a person by name, and access that belongs to nobody as what it is. */
function Actor({ by }: { by: NonNullable<SettingChange['by']> }) {
  const { label, title } = describeActorByName(by, null);
  return <span title={title}>{label}</span>;
}

function Change({
  catalogue,
  servers,
  change,
}: {
  catalogue: Catalogue;
  servers: ServerChoices;
  change: SettingChange;
}) {
  const { host, by, at } = change;
  const field = fieldOf(catalogue, change);
  const [before, after] = wordsOf(catalogue, change);
  const place = [field?.path[0], host && (servers.names.get(host) ?? host)];
  const name = (
    <>
      <span className="font-medium">{field?.label ?? change.key}</span>{' '}
      <span className="text-muted">{place.filter(Boolean).join(', ')}</span>
    </>
  );
  return (
    <li className={ROW}>
      {field ? (
        <Link
          href={hrefIn(catalogue, field)}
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
        <span className="text-muted">{before}</span>
        <span aria-hidden="true" className="mx-1 text-muted">
          →
        </span>
        <span className="sr-only"> to </span>
        {after}
      </span>
      {at ? (
        <Time value={at} className="text-right text-xs leading-5 text-muted">
          {agoInWords(at)}
        </Time>
      ) : null}
    </li>
  );
}

const OUTLINE = Array.from({ length: RECENT_SAVES }, (_, index) => (
  <div key={index} className={ROW}>
    <Bone className="my-1 h-3 w-40" />
    <Bone className="my-1 h-3 w-16" />
    <Bone className="my-1 h-3 w-28" />
    <Bone className="my-1 h-3 w-16" />
  </div>
));

/** The newest changes of every setting, the servers' own values included. */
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
  const view = useAdminView(recentSaves, RECENT_SAVES, null);
  /** The settings may be read after the changes, which are then not read again for them. */
  const first = useRef<number | null>(null);
  if (catalogue) first.current ??= revision;
  const saved = revision - (first.current ?? revision);
  const { data, error, stale, answered, retry } = useAdminRead(view, saved, ignoreDenied);
  const changes = (data?.changes ?? []).slice(0, RECENT_SAVES);
  const rows =
    catalogue &&
    changes.map((change) => (
      <Change
        key={[change.id, change.document, change.host, change.key].join('/')}
        {...{ catalogue, servers, change }}
      />
    ));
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
          {data && catalogue && !changes.length ? (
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
