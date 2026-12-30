'use client';

import Link from 'next/link';
import { useMemo, type ComponentProps, type ReactNode } from 'react';

import { ListArea } from '@/components/features/admin/list/ListHead';
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { rowOpener } from '@/components/features/admin/list/listKeyboard';
import { clockTime, listTime } from '@/components/features/admin/dates';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import type { AdminSandboxHistoryEvent } from '@/lib/api/adminSandboxes';
import { LiveText } from '@/lib/liveClock';

import { AccountName } from '../../accountNames';
import { DETAIL_LINK } from '../../console';
import { LoadMore } from '../../CursorList';
import { ago } from '../../shared';
import { Time, TimeWithUtc } from '../../Time';
import { useQueryFilters } from '../../useQueryFilters';
import { withoutRepeats } from './historyEvents';
import { changeOf, deletedAt, eventLabel } from './historyWords';

function detailValue(value: unknown): string {
  if (value === null) return 'null';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

const SOURCES: Record<AdminSandboxHistoryEvent['source'], string> = {
  system: 'Cloud Agent',
  admin: 'Administrator',
  host: 'Server',
};

/** Who or what brought it about: an account by its name, or else the part of the service. */
function By({ event }: { event: AdminSandboxHistoryEvent }) {
  const actor = event.actor_id;
  if (actor?.startsWith('admin:')) return <AccountName id={actor} />;
  return <span title={actor ?? undefined}>{SOURCES[event.source] ?? event.source}</span>;
}

interface Opened {
  event: string | null;
}
const openedFromQuery = (query: string): Opened => ({
  event: new URLSearchParams(query).get('event'),
});
const queryFromOpened = ({ event }: Opened) =>
  event === null ? '' : new URLSearchParams({ event }).toString();
const openEvent = ({ event }: Opened) => event;
const eventKey = (event: AdminSandboxHistoryEvent) => String(event.id);

function eventColumns(
  onOpen: (key: string) => void,
  /** The events at which the sandbox went because it was deleted. */
  deletions: ReadonlySet<number>,
): ListColumn<AdminSandboxHistoryEvent>[] {
  return [
    {
      key: 'what',
      label: 'What',
      cell: (event) => (
        <>
          <RowName onOpen={() => onOpen(eventKey(event))}>{eventLabel(event.event_type)}</RowName>
          <RowLine>{changeOf(event, deletions.has(event.id)) ?? `Event #${event.id}`}</RowLine>
        </>
      ),
    },
    {
      key: 'by',
      label: 'By',
      folds: 'phone',
      width: 'w-[30%]',
      cell: (event) => <By event={event} />,
    },
    {
      key: 'when',
      label: 'When',
      end: true,
      width: 'w-[20%] list-phone:w-[35%]',
      cell: (event) => (
        <Time value={event.created_at} className="text-muted">
          <LiveText read={() => ago(event.created_at)} />
        </Time>
      ),
    },
  ];
}

interface Shown {
  event: AdminSandboxHistoryEvent;
  /** The sandbox went at it because it was deleted. */
  deleted: boolean;
}

function EventFacts({ event, deleted }: Shown) {
  const change = changeOf(event, deleted);
  const details = Object.entries(event.details ?? {});
  const facts: [string, ReactNode][] = [
    ['When', <TimeWithUtc key="when" value={event.created_at} seconds />],
    ...(change ? ([['State', change]] as [string, ReactNode][]) : []),
    ['By', <By key="by" event={event} />],
    ['Source', event.source],
    ...(event.actor_id ? ([['Actor', event.actor_id]] as [string, ReactNode][]) : []),
    ['Generation', event.generation],
    ['Event', `#${event.id}, ${event.event_type}`],
  ];
  return (
    <>
      <Facts look="drawer">
        {facts.map(([label, value]) => (
          <Fact key={label} label={label}>
            {value}
          </Fact>
        ))}
      </Facts>
      {details.length ? (
        <>
          <h3 className="mb-1 mt-6 text-sm font-semibold">Details</h3>
          <Facts label="Details" look="drawer">
            {details.map(([label, value]) => (
              <Fact key={label} label={eventLabel(label)}>
                <span className="whitespace-pre-wrap font-mono text-[13px]">
                  {detailValue(value)}
                </span>
              </Fact>
            ))}
          </Facts>
        </>
      ) : null}
    </>
  );
}

const LIST = 'admin:sandbox:history';

function EventDrawer({ event, deleted, onClose }: Shown & { onClose: () => void }) {
  const opener = useMemo(() => rowOpener(eventKey(event), LIST), [event]);
  return (
    <Drawer
      title={eventLabel(event.event_type)}
      description={<Time value={event.created_at}>{listTime(event.created_at)}</Time>}
      onClose={onClose}
      returnFocus={opener}
      lang="en"
    >
      <EventFacts key={event.id} {...{ event, deleted }} />
    </Drawer>
  );
}

/** The section, whose way to the audit log does not wait for the history. */
export function HistoryFrame({
  sandboxId,
  observedAt,
  children,
}: {
  sandboxId: string;
  /** When what it shows was read. */
  observedAt?: string;
  children: ReactNode;
}) {
  const audit = new URLSearchParams({ target_type: 'sandbox', target_id: sandboxId });
  return (
    <Section
      id="sandbox-history-heading"
      // The heading's former id, for links that were saved with it.
      frameId="sandbox-trajectory-heading"
      title="History"
      actions={
        <>
          {observedAt ? (
            <span className="text-xs text-muted">
              Read <Time value={observedAt}>{clockTime(observedAt)}</Time>
            </span>
          ) : null}
          <Link
            href={`/admin/audit?${audit.toString()}`}
            className={`${DETAIL_LINK} inline-flex items-center text-sm [@media(pointer:coarse)]:min-h-11`}
          >
            Audit log
          </Link>
        </>
      }
    >
      {children}
    </Section>
  );
}

/** What has happened to the sandbox, newest first. A row opens everything recorded with it. */
export function HistorySection({
  sandboxId,
  events,
  observedAt,
  list,
}: {
  sandboxId: string;
  /** Oldest first. */
  events: AdminSandboxHistoryEvent[];
  observedAt: string;
  list: ComponentProps<typeof LoadMore>['list'];
}) {
  const [opened, setOpened] = useQueryFilters(openedFromQuery, queryFromOpened, openEvent);
  const rows = useMemo(() => withoutRepeats(events).reverse(), [events]);
  const deletions = useMemo(() => deletedAt(events), [events]);
  const columns = useMemo(
    () => eventColumns((event) => setOpened({ event }), deletions),
    [setOpened, deletions],
  );
  // Of all, since an address may name one that repeats another.
  const shown = events.find((event) => eventKey(event) === opened.event);
  return (
    <HistoryFrame sandboxId={sandboxId} observedAt={observedAt}>
      <ListArea>
        <ListTable
          name={LIST}
          label="History"
          what="events"
          columns={columns}
          rows={rows}
          rowKey={eventKey}
          open={shown ? opened.event : null}
          onWalk={(event) => setOpened({ event })}
          loading={false}
          empty="Nothing is recorded for this sandbox yet."
          more={<LoadMore list={list} what="events" className="pt-3" />}
        />
      </ListArea>
      {shown ? (
        <EventDrawer
          event={shown}
          deleted={deletions.has(shown.id)}
          onClose={() => setOpened({ event: null })}
        />
      ) : null}
    </HistoryFrame>
  );
}
