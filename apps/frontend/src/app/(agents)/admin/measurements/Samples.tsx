'use client';

import { useCallback, useMemo, type Ref } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { linkFilter } from '@/components/features/admin/list/listFilters';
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
import { listMeasurements, type MeasurementSummary } from '@/lib/api/adminMeasurements';

import { useAdminView } from '../adminKept';
import { LoadMore } from '../CursorList';
import { samples } from '../reads/measurements';
import { ServerName } from '../serverName';
import { useHostNames } from '../serverNames';
import { dateTime, timeTitle } from '../shared';
import { useCursorPages } from '../useCursorPages';
import { LISTED_OPERATIONS, operationLabel, operationName } from './present';
import { SampleDrawer, SAMPLES } from './SampleDrawer';
import { SampleDuration, SampleResult } from './sampleParts';
import {
  EMPTY_SELECTION,
  linkedFilters,
  sampleFilters,
  type MeasurementSelection,
} from './selection';

const ALL = 'all';
/** Every run records its startup now, so the samples of them are from before that. */
const STARTUP = 'attempt.startup';
const VIEWS = [
  { value: ALL, label: 'All' },
  ...LISTED_OPERATIONS.filter((operation) => operation !== STARTUP).map((operation) => ({
    value: operation,
    label: operationName(operation),
  })),
  { value: STARTUP, label: 'Earlier startups' },
];

const sampleKey = (row: MeasurementSummary) => row.measurement_id;

const columnsOf = (
  onOpen: (id: string) => void,
  servers: ReadonlyMap<string, string>,
): ListColumn<MeasurementSummary>[] => [
  {
    key: 'operation',
    label: 'Operation',
    bones: ['w-32'],
    cell: (row) => (
      <>
        <RowName reach onOpen={() => onOpen(row.measurement_id)}>
          {operationLabel(row)}
        </RowName>
        <RowLine className={PHONE_LINE}>
          <SampleResult of={row} />
          {row.host_id ? (
            <>
              {' · '}
              <ServerName host={row.host_id} given={servers.get(row.host_id)} />
            </>
          ) : null}
        </RowLine>
      </>
    ),
  },
  {
    key: 'duration',
    label: 'Duration',
    end: true,
    width: 'w-[12%] list-narrow:w-[11%] list-phone:w-[4.75rem]',
    cell: (row) => <SampleDuration of={row} />,
  },
  {
    key: 'result',
    label: 'Result',
    folds: 'phone',
    width: 'w-[18%] list-narrow:w-[21.5%]',
    cell: (row) => <SampleResult of={row} />,
  },
  {
    key: 'server',
    label: 'Server',
    folds: 'phone',
    width: 'w-[18%] list-narrow:w-[20.5%]',
    cell: (row) =>
      row.host_id ? (
        <ServerName host={row.host_id} given={servers.get(row.host_id)} className="text-muted" />
      ) : null,
  },
  {
    key: 'time',
    label: 'Time',
    end: true,
    width: 'w-40 list-phone:w-[6.75rem]',
    bones: ['w-24'],
    cell: (row) => (
      <span
        className="text-muted"
        title={`${timeTitle(row.observed_at) ?? ''}\nReceived ${dateTime(row.received_at)}`}
      >
        {listTime(row.observed_at)}
      </span>
    ),
  },
];

/** The view that the selection stands for: none for several operations, or one not listed. */
function viewOf({ operation }: MeasurementSelection): string | null {
  if (operation.length === 0) return ALL;
  const [only] = operation;
  return operation.length === 1 && LISTED_OPERATIONS.includes(only) ? only : null;
}

/** Every sample of the run, or of every run, newest first. One opens in a drawer. */
export function Samples({
  selection,
  runId,
  titleRef,
  everyRun,
  update,
  onDenied,
  refreshKey,
  unsettled,
}: {
  selection: MeasurementSelection;
  runId: string | null;
  titleRef: Ref<HTMLHeadingElement>;
  /** The link names records, wherever they are. */
  everyRun: boolean;
  update: (patch: Partial<MeasurementSelection>) => void;
  onDenied: () => void;
  refreshKey: number;
  /** The list may still say that the run is gone, so no error about it is shown yet. */
  unsettled: boolean;
}) {
  const filters = sampleFilters(selection, runId);
  const list = useCursorPages({
    first: useAdminView(samples, filters),
    refreshKey,
    next: async (after, { read_at }, signal) => ({
      ...(await listMeasurements({ ...filters, after }, signal)),
      read_at,
    }),
    merge: (previous, next) => ({
      ...next,
      measurements: [...previous.measurements, ...next.measurements],
    }),
    onDenied,
  });
  const { page } = list;
  const error = unsettled ? null : list.error;
  const rows = page?.measurements ?? null;
  const open = selection.measurement;
  const onOpen = useCallback((id: string) => update({ measurement: id }), [update]);
  const servers = useHostNames();
  const columns = useMemo(() => columnsOf(onOpen, servers), [onOpen, servers]);
  const linked = linkedFilters(selection);
  const clear = () => update({ ...EMPTY_SELECTION, run: selection.run });
  const from = everyRun ? ['From every run'] : [];
  // A row of the timings is of one path, agent and profile, for which there is no filter.
  if (viewOf(selection) === STARTUP) from.push('From every startup path, agent and profile');

  return (
    <Section
      id={SAMPLES.heading}
      title="Samples"
      titleRef={titleRef}
      ruled={false}
      actions={
        from.length ? (
          <span className="text-[13px] leading-5 text-muted">{from.join(' · ')}</span>
        ) : null
      }
    >
      <ListArea>
        <ListToolbar
          views={{
            items: VIEWS,
            current: viewOf(selection),
            onChange: (view) =>
              update({ operation: view === ALL ? [] : [view], measurement: null }),
          }}
          filters={linked.map((filter) =>
            linkFilter({
              key: filter.key,
              label: filter.label,
              applied: filter.value,
              onRemove: () => update({ ...filter.clear, measurement: null }),
            }),
          )}
          onClearFilters={clear}
        />
        {page && error !== null ? (
          <ListStale
            readAt={page.read_at}
            reason={error}
            busy={list.reading}
            onRetry={list.retry}
          />
        ) : null}
        {/* Why there are none, in the server's words. */}
        <div title={page?.empty_reason}>
          <ListTable
            // The rows of another run are gone at once, where those of another view are dimmed.
            key={runId}
            name={SAMPLES.list}
            label="Samples"
            what="samples"
            columns={columns}
            rows={rows}
            rowKey={sampleKey}
            open={open}
            onWalk={onOpen}
            loading={page === null && (list.loading || unsettled)}
            error={error}
            onRetry={list.retry}
            filtered={linked.length > 0 || selection.operation.length > 0}
            onClearFilters={clear}
            empty="No samples yet. While measurement is on, opening a terminal or browsing files adds them."
            more={<LoadMore list={list} what="samples" className="pt-3" />}
          />
        </div>
      </ListArea>

      {open === null ? null : (
        <SampleDrawer
          id={open}
          listed={rows?.find((row) => row.measurement_id === open)}
          onOpening={(interaction_id) =>
            update({ ...(runId ? { run: runId } : {}), interaction_id, measurement: null })
          }
          onClose={() => update({ measurement: null })}
          onDenied={onDenied}
          refreshKey={refreshKey}
        />
      )}
    </Section>
  );
}
