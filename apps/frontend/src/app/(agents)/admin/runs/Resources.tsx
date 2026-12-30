'use client';

import type { ReactNode } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListArea } from '@/components/features/admin/list/ListHead';
import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { Disclosure } from '@/components/ui/Disclosure';

import { cpuMs, formatBinaryBytes, wholeDuration } from '@/lib/metricFormat';
import type { TurnResourceSummaryApi } from '@/lib/api/adminRuns';
import type { Span } from '@/lib/api/agents/spans';
import {
  callDuration,
  callPlaces,
  isMeasured,
  processObservation,
  sawExit,
  spansOfKind,
  type ProcessObservation,
} from '@/lib/trajectory/spans';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import { Duration } from '@/components/ui/Duration';

import { ReadNotice } from '../ReadNotice';
import { useAdminView } from '../adminKept';
import { attemptTrajectory } from '../reads/activity';
import { turnSummaryRows } from './presentTurnResources';
import { EMPTY_VALUE, FINE_PRINT } from '../console';
import { CAVEAT, SECTION_TEXT } from './detail';
import { countOf } from '../shared';
import { useAdminRead } from '../useAdminRead';

const UNAVAILABLE = 'Unavailable';

/** A table cell's figure, set quietly when there is none. */
function Figure({ value }: { value: string | null }) {
  return value === null ? <span className={EMPTY_VALUE}>{UNAVAILABLE}</span> : value;
}

function Length({ ms }: { ms: number | null | undefined }) {
  return <Duration whole ms={ms} none={<Figure value={null} />} />;
}

export function Resources({
  jobId,
  attemptId,
  refreshKey,
  onAccessDenied,
  tokens,
}: {
  jobId: string;
  attemptId: number;
  /** What a Refresh of the turn changes. */
  refreshKey: number;
  onAccessDenied: () => void;
  /** The turn's tokens, which stand beside what its sandbox used. */
  tokens: ReactNode;
}) {
  const {
    data: attempt,
    error,
    loading,
    stale,
    retry,
  } = useAdminRead(useAdminView(attemptTrajectory, jobId, attemptId), refreshKey, onAccessDenied);

  const calls = spansOfKind(attempt?.spans ?? [], 'tool');
  const observation = attempt ? processObservation(attempt) : null;
  const measured = Boolean(attempt?.member_window || observation || calls.length);
  return (
    <>
      <div className="grid gap-x-12 gap-y-9 lg:grid-cols-2">
        {tokens}
        <AgentAndTools summary={attempt?.member_window ?? null}>
          <ReadNotice error={error} stale={stale} what="figures" onRetry={retry} className="mb-4" />
          {loading && !attempt ? <LoadingLine>Loading measurements…</LoadingLine> : null}
          {attempt && !attempt.member_window ? (
            <p className={SECTION_TEXT}>
              {measured
                ? 'No resource measurements were recorded for this turn.'
                : 'Nothing was measured for this turn.'}
            </p>
          ) : null}
        </AgentAndTools>
      </div>
      {attempt && measured ? (
        <ToolCalls
          calls={calls}
          processes={spansOfKind(attempt.spans, 'process')}
          observation={observation}
        />
      ) : null}
    </>
  );
}

/** The process events the observer lost, after its state, when it lost any. */
function eventsLost({ eventsLost: count }: ProcessObservation): string {
  return count ? ` · ${countOf(count, 'event', 'events')} lost` : '';
}

const COLLECTION: Record<string, string> = {
  interrupted: 'Collection interrupted',
  collecting: 'Still collecting',
};

/** What the agent and its tools used, with caveats attached to their values. */
function AgentAndTools({
  summary,
  children,
}: {
  summary: TurnResourceSummaryApi | null;
  /** What stands over the figures, or in their place. */
  children: ReactNode;
}) {
  return (
    <Section
      id="agent-and-tools-heading"
      title="Agent and tools"
      actions={summary ? <Aside>{COLLECTION[summary.state]}</Aside> : null}
    >
      {children}
      {summary ? (
        <Facts label="Agent and tools">
          {turnSummaryRows(summary).map((row) => (
            <Fact
              key={row.label}
              label={row.label}
              tone={row.value === UNAVAILABLE ? 'muted' : 'default'}
              detail={row.detail}
            >
              {row.value}
            </Fact>
          ))}
        </Facts>
      ) : null}
    </Section>
  );
}

/** What a section's figures cover, at the far end of its heading. */
function Aside({ warning = false, children }: { warning?: boolean; children: ReactNode }) {
  if (!children) return null;
  return (
    <span className={`text-[13px] ${warning ? 'text-status-warning' : 'text-muted'}`}>
      {children}
    </span>
  );
}

/** A call and its place among the attempt's calls, by which the processes name it. */
interface PlacedCall {
  call: Span;
  place: number;
}

const FIGURE = {
  folds: 'phone',
  end: true,
  width: 'w-[13%] list-narrow:w-[14%]',
  bones: ['w-10'],
} as const;

const TOOL_COLUMNS: ListColumn<PlacedCall>[] = [
  {
    key: 'tool',
    label: 'Tool',
    cell: ({ call, place }) => (
      <>
        <span className="font-medium">{call.name || 'Tool'}</span>
        <RowLine>
          Call {place}
          {call.facts.process_resources_partial ? ' · Incomplete' : ''}
        </RowLine>
        <RowLine className="truncate font-mono">
          <span title={call.facts.call_id}>{call.facts.call_id}</span>
        </RowLine>
        <RowLine className={PHONE_LINE}>
          CPU <Figure value={wholeDuration(cpuMs(call.facts.cpu_usec))} /> · memory{' '}
          <Figure value={formatBinaryBytes(call.facts.mem_peak_bytes)} /> · read{' '}
          <Figure value={formatBinaryBytes(call.facts.io_read_bytes)} /> · written{' '}
          <Figure value={formatBinaryBytes(call.facts.io_write_bytes)} />
        </RowLine>
      </>
    ),
  },
  {
    key: 'time',
    label: 'Time',
    end: true,
    width: 'w-[17%] list-phone:w-[36%]',
    cell: ({ call }) => (
      <>
        <Length ms={callDuration(call)} />
        <RowLine>{isMeasured(call) ? 'Exact · hooks' : 'Approximate · messages'}</RowLine>
      </>
    ),
  },
  {
    ...FIGURE,
    key: 'cpu',
    label: 'CPU time',
    width: 'w-[16%]',
    cell: ({ call }) => <Length ms={cpuMs(call.facts.cpu_usec)} />,
  },
  {
    ...FIGURE,
    key: 'memory',
    label: 'Most memory',
    width: 'w-[16%]',
    cell: ({ call }) => <Figure value={formatBinaryBytes(call.facts.mem_peak_bytes)} />,
  },
  {
    ...FIGURE,
    key: 'read',
    label: 'Read',
    cell: ({ call }) => <Figure value={formatBinaryBytes(call.facts.io_read_bytes)} />,
  },
  {
    ...FIGURE,
    key: 'written',
    label: 'Written',
    cell: ({ call }) => <Figure value={formatBinaryBytes(call.facts.io_write_bytes)} />,
  },
];

const placeOf = ({ place }: PlacedCall) => String(place);

/** How much of the turn's processes was seen, and by what. */
function Observed({ observation }: { observation: ProcessObservation | null }) {
  if (!observation) return <Aside>Process observation unavailable</Aside>;
  const { observer, complete } = observation;
  return (
    <Aside warning={!complete}>
      <span title={`Process observer: ${observer}`}>
        {complete
          ? 'All processes observed'
          : `Some processes were not observed${eventsLost(observation)}; values may be lower bounds`}
      </span>
    </Aside>
  );
}

/** The calls, and every process they and the agent started, folded. */
function ToolCalls({
  calls,
  processes,
  observation,
}: {
  calls: Span[];
  processes: Span[];
  observation: ProcessObservation | null;
}) {
  return (
    <Section
      id="tool-calls-heading"
      title="Tool calls"
      about="CPU and I/O cover the processes a tool call started that have exited. Memory is the peak of its largest single process, not of all of them together."
      actions={<Observed observation={observation} />}
      ruled={false}
    >
      <ListArea>
        <ListTable
          name="admin:turn:tools"
          label="Tool calls"
          what="tool calls"
          columns={TOOL_COLUMNS}
          rows={calls.map((call, index) => ({ call, place: index + 1 }))}
          rowKey={placeOf}
          loading={false}
          empty="No tool resource measurements recorded."
        />
      </ListArea>
      <Processes processes={processes} calls={calls} truncated={observation?.truncated === true} />
    </Section>
  );
}

const PROCESS_COLUMNS = [
  'Process',
  'PID',
  'Tool calls',
  'CPU',
  'Peak memory',
  'Read / write',
  'Exit',
];
const PROCESS_NUMERIC = new Set(['PID', 'CPU', 'Peak memory', 'Read / write']);

function Processes({
  processes,
  calls,
  truncated,
}: {
  processes: Span[];
  /** The attempt's calls, which the table names by their places. */
  calls: Span[];
  truncated: boolean;
}) {
  const figure = `${DATA_TD} ${NUMERIC} whitespace-nowrap`;
  return (
    <Disclosure
      className="border-y border-border/60"
      row
      summary={
        <>
          <span className="min-w-0 flex-1">Processes</span>
          <span className="text-[13px] font-normal tabular-nums text-muted">
            {processes.length} recorded
          </span>
        </>
      }
      summaryClassName={`!px-0 py-2.5 ${SECTION_HEADING}`}
    >
      <div className="pb-3">
        {processes.length ? (
          <TableScroll label="Processes table">
            <table className={DATA_TABLE}>
              <thead>
                <tr>
                  {PROCESS_COLUMNS.map((label) => (
                    <th
                      key={label}
                      scope="col"
                      className={`${DATA_TH} ${PROCESS_NUMERIC.has(label) ? 'text-right' : ''}`}
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {processes.map((process) => (
                  <tr key={process.no} className={DATA_ROW}>
                    <th
                      scope="row"
                      className={`${DATA_TD} min-w-28 max-w-48 break-all text-left font-normal`}
                    >
                      {process.name || 'Unknown'}
                    </th>
                    <td className={figure}>{process.facts.pid}</td>
                    <td className={DATA_TD}>
                      {callPlaces(process, calls).join(', ') || (
                        <span className={EMPTY_VALUE}>Unattributed</span>
                      )}
                    </td>
                    <td className={figure}>
                      <Length ms={cpuMs(process.facts.cpu_usec)} />
                    </td>
                    <td className={figure}>
                      <Figure value={formatBinaryBytes(process.facts.mem_peak_bytes)} />
                    </td>
                    <td className={figure}>
                      <Figure value={formatBinaryBytes(process.facts.io_read_bytes)} /> /{' '}
                      <Figure value={formatBinaryBytes(process.facts.io_write_bytes)} />
                    </td>
                    <td className={DATA_TD}>
                      {sawExit(process) ? (
                        (process.facts.exit_code ?? UNAVAILABLE)
                      ) : (
                        <span className={EMPTY_VALUE}>Not observed</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <p className={FINE_PRINT}>No process records available.</p>
        )}
        {truncated && <p className={`mt-2 ${CAVEAT}`}>Process records are truncated.</p>}
      </div>
    </Disclosure>
  );
}
