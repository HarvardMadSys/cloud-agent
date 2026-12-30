'use client';

import { useMemo, useRef } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import type { ListFilter } from '@/components/features/admin/list/listFilters';
import { ListArea, ListStale } from '@/components/features/admin/list/ListHead';
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { listTime } from '@/components/features/admin/list/listTime';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { Section } from '@/components/ui/Section';
import type { AdminStartup, AdminStartupSummary, StartupState } from '@/lib/api/adminStartups';

import { LoadMore } from '../../CursorList';
import type { startups } from '../../reads/startups';
import { ServerName } from '../../serverName';
import { useHostNames } from '../../serverNames';
import { timeTitle } from '../../shared';
import type { CursorPages } from '../../useCursorPages';
import { agentLine, turnLine } from './presentStartups';
import { pathName, STATE_NAMES } from './startupNames';
import { StartupDuration, StartupResult } from './startupParts';

export type StartupPage = Awaited<ReturnType<typeof startups.read>>;

const ALL = 'all';
const VIEWS: { value: StartupState | typeof ALL; label: string }[] = [
  { value: ALL, label: 'All' },
  ...(['open', 'done', 'failed', 'stopped', 'lost'] as const).map((state) => ({
    value: state,
    label: STATE_NAMES[state],
  })),
];

/** The list that a startup's drawer opens over, and the heading of its section. */
export const STARTUPS = { list: 'admin:measurements:startups', heading: 'startups-heading' };

const startupKey = (row: AdminStartup) => String(row.attempt_id);

type Servers = ReadonlyMap<string, string>;

function Server({ of: { host, physical_host }, servers }: { of: AdminStartup; servers: Servers }) {
  if (host === null) return 'No server';
  return <ServerName host={host} given={servers.get(host)} reported={physical_host} />;
}

const columnsOf = (onOpen: (id: string) => void, servers: Servers): ListColumn<AdminStartup>[] => [
  {
    key: 'path',
    label: 'Path',
    bones: ['w-32', 'w-40'],
    cell: (row) => (
      <>
        <RowName
          reach
          name={[
            pathName(row.path),
            agentLine(row.runtime, row.runtime_version),
            turnLine(row),
            listTime(row.started_at),
          ].join(', ')}
          onOpen={() => onOpen(startupKey(row))}
        >
          {pathName(row.path)}
        </RowName>
        <RowLine>
          {agentLine(row.runtime, row.runtime_version)} · {turnLine(row)}
        </RowLine>
        <RowLine className={PHONE_LINE}>
          <StartupResult state={row.state} /> · <Server of={row} servers={servers} />
        </RowLine>
      </>
    ),
  },
  {
    key: 'duration',
    label: 'Duration',
    end: true,
    width: 'w-[12%] list-phone:w-[4.75rem]',
    cell: (row) => <StartupDuration of={row} />,
  },
  {
    key: 'result',
    label: 'Result',
    folds: 'phone',
    width: 'w-[15%] list-narrow:w-[17%]',
    cell: (row) => <StartupResult state={row.state} />,
  },
  {
    key: 'server',
    label: 'Server',
    folds: 'phone',
    width: 'w-[18%] list-narrow:w-[22%]',
    cell: (row) => (
      <span className="text-muted">
        <Server of={row} servers={servers} />
      </span>
    ),
  },
  {
    key: 'started',
    label: 'Started',
    end: true,
    width: 'w-40 list-phone:w-[6.75rem]',
    bones: ['w-24'],
    cell: (row) => (
      <span className="text-muted" title={timeTitle(row.started_at)}>
        {listTime(row.started_at)}
      </span>
    ),
  },
];

/** The startup of every run, newest first. One opens in a drawer. */
export function StartupList({
  list,
  totals,
  fromAnyTime,
  state,
  open,
  filters,
  onState,
  onOpen,
  onClear,
}: {
  list: CursorPages<StartupPage>;
  /** How many stand how: null while they are counted, undefined where they are not. */
  totals: AdminStartupSummary['startups'] | null | undefined;
  /** A link named a turn or a task, and the period does not count. */
  fromAnyTime: boolean;
  state: StartupState | null;
  open: string | null;
  filters: ListFilter[];
  onState: (state: StartupState | null) => void;
  /** Pass a stable function: every row is drawn again with another. */
  onOpen: (id: string) => void;
  onClear: () => void;
}) {
  const { page, error } = list;
  // With a ref the heading can take the focus, which a closing drawer without its row gives it.
  const title = useRef<HTMLHeadingElement>(null);
  const rows = page?.startups ?? null;
  const servers = useHostNames();
  const columns = useMemo(() => columnsOf(onOpen, servers), [onOpen, servers]);
  /** Of those that did not end well. How many there are in all stands over the list. */
  const countIn = (view: StartupState | typeof ALL) =>
    view === ALL || view === 'done' ? undefined : totals && totals[view];
  /** A page looks at so many runs, and none of those may match. */
  const further = rows?.length === 0 && list.hasMore;
  return (
    <Section
      id={STARTUPS.heading}
      title="Startups"
      titleRef={title}
      ruled={false}
      actions={fromAnyTime ? <span className="text-[13px] text-muted">From any time</span> : null}
    >
      <ListArea>
        <ListToolbar
          views={{
            items: VIEWS.map((view) => ({ ...view, count: countIn(view.value) })),
            current: state ?? ALL,
            onChange: (view) => onState(view === ALL ? null : view),
          }}
          filters={filters}
          onClearFilters={onClear}
        />
        {page && error !== null ? (
          <ListStale
            readAt={page.read_at}
            reason={error}
            busy={list.reading}
            onRetry={list.retry}
          />
        ) : null}
        <ListTable
          name={STARTUPS.list}
          label="Startups"
          what="startups"
          columns={columns}
          rows={rows}
          rowKey={startupKey}
          open={open}
          onWalk={onOpen}
          loading={list.loading}
          error={error}
          onRetry={list.retry}
          filtered={!further && (state !== null || filters.some(({ applied }) => applied !== null))}
          onClearFilters={onClear}
          empty={
            further
              ? 'None among the newest turns that were looked through. Show more to look further.'
              : 'No startups.'
          }
          more={<LoadMore list={list} what="startups" className="pt-3" />}
        />
      </ListArea>
    </Section>
  );
}
