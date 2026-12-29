'use client';

import { Disclosure } from '@/components/ui/Disclosure';

import { formatBinaryBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { AdminAttemptTrajectory, TurnResourceSummaryApi } from '@/lib/api/adminRuns';
import type { Span } from '@/lib/api/agents/spans';
import {
  callDuration,
  isMeasured,
  callPlaces,
  processObservation,
  sawExit,
  spansOfKind,
} from '@/lib/trajectory/spans';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { ReadNotice } from '../ReadNotice';
import { useAdminView } from '../adminKept';
import { attemptTrajectory } from '../reads/activity';
import { turnSummaryRows } from './presentTurnResources';
import { EMPTY_VALUE, FINE_PRINT, HeadingAbout } from '../console';
import { CAVEAT, SECTION_TEXT } from './detail';
import { countOf } from '../shared';
import { useAdminRead } from '../useAdminRead';

const UNAVAILABLE = 'Unavailable';

/** A table cell's figure, set quietly when there is none. */
function Figure({ value }: { value: string | null }) {
  return value === null ? <span className={EMPTY_VALUE}>{UNAVAILABLE}</span> : value;
}

export function Resources({
  jobId,
  attemptId,
  refreshKey,
  onAccessDenied,
}: {
  jobId: string;
  attemptId: number;
  /** What a Refresh of the turn changes. */
  refreshKey: number;
  onAccessDenied: () => void;
}) {
  const {
    data: attempt,
    error,
    loading,
    stale,
    retry,
  } = useAdminRead(useAdminView(attemptTrajectory, jobId, attemptId), refreshKey, onAccessDenied);

  return (
    <Section id="resources-heading" title="Tools and resources">
      <ReadNotice error={error} stale={stale} what="figures" onRetry={retry} className="mb-4" />
      {loading && !attempt ? (
        <LoadingLine>Loading resources…</LoadingLine>
      ) : (
        attempt && <AttemptResources attempt={attempt} />
      )}
    </Section>
  );
}

/** The attempt's measurements, with caveats attached to their values. */
function AttemptResources({ attempt }: { attempt: AdminAttemptTrajectory }) {
  const calls = spansOfKind(attempt.spans, 'tool');
  const observation = processObservation(attempt);
  if (!attempt.member_window && !observation && !calls.length) {
    return <p className={SECTION_TEXT}>Resource measurements are unavailable for this turn.</p>;
  }
  return (
    <div className="flex flex-col gap-7">
      {attempt.member_window ? (
        <TurnResourceSummary summary={attempt.member_window} />
      ) : (
        <p className={SECTION_TEXT}>No resource measurements were recorded for this turn.</p>
      )}
      <div>
        <HeadingAbout
          name="Tool calls"
          about="CPU and I/O cover the processes a tool call started that have exited. Memory is the peak of its largest single process, not of all of them together."
        >
          <h3 className={SECTION_HEADING}>Tool calls</h3>
        </HeadingAbout>
        <div className={`mb-2 space-y-1 ${FINE_PRINT}`}>
          {observation ? (
            <p>
              Process observer: {observation.observer} ·{' '}
              {observation.complete ? 'Complete' : 'Incomplete'}
              {observation.eventsLost > 0 &&
                ` · ${countOf(observation.eventsLost, 'event', 'events')} lost`}
            </p>
          ) : (
            <p>Process observation unavailable.</p>
          )}
          {observation?.complete === false && (
            <p className="text-status-warning">
              Some processes were not fully observed, so the values may be lower bounds.
            </p>
          )}
        </div>
        <ToolCalls calls={calls} />
      </div>
      <Processes
        processes={spansOfKind(attempt.spans, 'process')}
        calls={calls}
        truncated={observation?.truncated === true}
      />
    </div>
  );
}

function TurnResourceSummary({ summary }: { summary: TurnResourceSummaryApi }) {
  return (
    <div role="group" aria-label="Resource summary">
      <p className={FINE_PRINT}>
        Agent and tools
        {summary.state === 'interrupted' ? ' · Collection interrupted' : ''}
        {summary.state === 'collecting' ? ' · Still collecting' : ''}
      </p>
      <Facts className="mt-1 border-t border-border/60">
        {turnSummaryRows(summary).map((row) => (
          <Fact
            key={row.label}
            label={row.label}
            figure
            tone={row.value === 'Unavailable' ? 'muted' : 'default'}
            detail={row.detail}
          >
            {row.value}
          </Fact>
        ))}
      </Facts>
    </div>
  );
}

const TOOL_COLUMNS = [
  'Tool',
  'Duration',
  'Timing',
  'Process CPU',
  'Largest process peak',
  'Read',
  'Write',
];
const TOOL_NUMERIC = new Set(['Duration', 'Process CPU', 'Largest process peak', 'Read', 'Write']);

function ToolCalls({ calls }: { calls: Span[] }) {
  if (!calls.length) {
    return <p className={SECTION_TEXT}>No tool resource measurements recorded.</p>;
  }
  const figure = `${DATA_TD} ${NUMERIC} whitespace-nowrap`;
  return (
    <TableScroll label="Tool calls table">
      <table className={DATA_TABLE}>
        <thead>
          <tr>
            {TOOL_COLUMNS.map((label) => (
              <th
                key={label}
                scope="col"
                className={`${DATA_TH} ${TOOL_NUMERIC.has(label) ? 'text-right' : ''}`}
              >
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {calls.map((call, index) => (
            <tr key={call.no} className={DATA_ROW}>
              <th scope="row" className={`${DATA_TD} min-w-48 max-w-64 text-left font-normal`}>
                <span className="break-all font-medium text-foreground">{call.name || 'Tool'}</span>
                <span className="block text-xs text-secondary">
                  Call {index + 1}
                  {call.facts.process_resources_partial ? ' · Incomplete' : ''}
                </span>
                <span className="block break-all font-mono text-xs text-muted">
                  {call.facts.call_id}
                </span>
              </th>
              <td className={figure}>
                <Figure value={formatDuration(callDuration(call))} />
              </td>
              <td className={`${DATA_TD} whitespace-nowrap`}>
                {isMeasured(call) ? 'Exact · hooks' : 'Approximate · messages'}
              </td>
              <td className={figure}>
                <Figure value={formatCpu(call.facts.cpu_usec)} />
              </td>
              <td className={figure}>
                <Figure value={formatBinaryBytes(call.facts.mem_peak_bytes)} />
              </td>
              <td className={figure}>
                <Figure value={formatBinaryBytes(call.facts.io_read_bytes)} />
              </td>
              <td className={figure}>
                <Figure value={formatBinaryBytes(call.facts.io_write_bytes)} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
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
      summary={`Processes (${processes.length} recorded)`}
      summaryClassName={`py-2.5 ${SECTION_HEADING}`}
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
                      <Figure value={formatCpu(process.facts.cpu_usec)} />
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
