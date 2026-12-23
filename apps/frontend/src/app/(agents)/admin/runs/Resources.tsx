'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useEffect, useState } from 'react';

import { formatBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { AgentAttemptTelemetryApi, AttemptResourcesApi } from '@/lib/api/agents';
import { getAdminAttemptResources } from '@/lib/api/adminRuns';
import { getErrorMessage } from '@/lib/utils/errors';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { countOf } from '../hosts/format';
import { turnSummaryRows } from './presentTurnResources';
import { EMPTY_VALUE, FINE_PRINT } from '../console';
import { accessDenied } from '../shared';
import { CAVEAT, SECTION_TEXT } from './detail';

const UNAVAILABLE = 'Unavailable';

/** A table cell's figure, set quietly when there is none. */
function Figure({ value }: { value: string | null }) {
  return value === null ? <span className={EMPTY_VALUE}>{UNAVAILABLE}</span> : value;
}

const TIMING: Record<string, string> = {
  exact: 'Exact · hooks',
  message: 'Approximate · messages',
};

export function Resources({
  jobId,
  attemptId,
  onAccessDenied,
}: {
  jobId: string;
  attemptId: number;
  onAccessDenied: () => void;
}) {
  const [telemetry, setTelemetry] = useState<AgentAttemptTelemetryApi | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setTelemetry(null);
    setLoading(true);
    setError(null);
    getAdminAttemptResources(jobId, attemptId, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setTelemetry(next);
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted) {
          if (accessDenied(e)) onAccessDenied();
          else setError(getErrorMessage(e));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [jobId, attemptId, revision, onAccessDenied]);

  return (
    <Section id="resources-heading" title="Tools and resources">
      {error && (
        <RetryNotice
          className="mb-4 text-sm"
          message={error}
          label="Retry"
          onRetry={() => setRevision((value) => value + 1)}
        />
      )}
      {loading ? (
        <LoadingLine>Loading resources…</LoadingLine>
      ) : (
        telemetry &&
        (telemetry.resources ? (
          <div className="flex flex-col gap-7">
            <TurnResourceSummary telemetry={telemetry} />
            <ResourceReadings resources={telemetry.resources} />
          </div>
        ) : (
          <p className={SECTION_TEXT}>Resource measurements are unavailable for this turn.</p>
        ))
      )}
    </Section>
  );
}

/** The process events the observer lost, after its state, when it lost any. */
function eventsLost(count: number | null | undefined): string {
  return count ? ` · ${countOf(count, 'event', 'events')} lost` : '';
}

/** The turn's measurements, with caveats attached to their values. */
function TurnResourceSummary({ telemetry }: { telemetry: AgentAttemptTelemetryApi }) {
  const summary = telemetry.resources?.turn_summary ?? null;
  if (!summary) {
    return <p className={SECTION_TEXT}>No resource measurements were recorded for this turn.</p>;
  }
  const rows = turnSummaryRows(summary);
  return (
    <div role="group" aria-label="Resource summary">
      <p className={FINE_PRINT}>
        Agent and tools
        {summary.state === 'interrupted' ? ' · Collection interrupted' : ''}
        {summary.state === 'collecting' ? ' · Still collecting' : ''}
      </p>
      <Facts className="mt-1 border-t border-border/60">
        {rows.map((row) => (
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

function ResourceReadings({ resources }: { resources: AttemptResourcesApi }) {
  const observerPartial =
    Boolean(resources.process_observer) &&
    (!resources.process_observation_complete ||
      Boolean(resources.processes_truncated) ||
      (resources.process_events_lost ?? 0) > 0);

  return (
    <>
      <div>
        <h3 className={SECTION_HEADING}>Tool calls</h3>
        <div className={`mb-2 space-y-1 ${FINE_PRINT}`}>
          {resources.process_observer ? (
            <p>
              Process observer: {resources.process_observer} ·{' '}
              {observerPartial ? 'Incomplete' : 'Complete'}
              {eventsLost(resources.process_events_lost)}
            </p>
          ) : (
            <p>Process observation unavailable.</p>
          )}
          {observerPartial && (
            <p className="text-status-warning">
              Some processes were not fully observed. Attributed resource values may be lower
              bounds.
            </p>
          )}
          <p>
            Tool CPU and I/O cover attributable exited processes. Memory is the largest single
            process peak, not the tool’s combined peak.
          </p>
        </div>
        <ToolCalls tools={resources.tool_calls ?? []} />
        {resources.tool_calls_truncated && (
          <p className={`mt-2 ${CAVEAT}`}>
            Tool records are truncated; this is not a complete list.
          </p>
        )}
      </div>
      <Processes
        processes={resources.processes ?? []}
        truncated={Boolean(resources.processes_truncated)}
      />
      <WholeTurnSamples resources={resources} />
    </>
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

function ToolCalls({ tools }: { tools: NonNullable<AttemptResourcesApi['tool_calls']> }) {
  if (!tools.length) {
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
          {tools.map((tool) => (
            <tr key={tool.call_seq} className={DATA_ROW}>
              <th scope="row" className={`${DATA_TD} min-w-48 max-w-64 text-left font-normal`}>
                <span className="break-all font-medium text-foreground">
                  {tool.tool_name || 'Tool'}
                </span>
                <span className="block text-xs text-secondary">
                  Call {tool.call_seq}
                  {tool.process_resources_partial ? ' · Incomplete' : ''}
                </span>
                <span className="block break-all font-mono text-xs text-muted">
                  {tool.tool_use_id}
                </span>
              </th>
              <td className={figure}>
                <Figure value={formatDuration(tool.duration_ms)} />
              </td>
              <td className={`${DATA_TD} whitespace-nowrap`}>
                <Figure value={TIMING[tool.timing_source] ?? null} />
              </td>
              <td className={figure}>
                <Figure value={formatCpu(tool.process_cpu_usec)} />
              </td>
              <td className={figure}>
                <Figure value={formatBytes(tool.process_mem_peak_bytes)} />
              </td>
              <td className={figure}>
                <Figure value={formatBytes(tool.process_io_read_bytes)} />
              </td>
              <td className={figure}>
                <Figure value={formatBytes(tool.process_io_write_bytes)} />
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
  truncated,
}: {
  processes: NonNullable<AttemptResourcesApi['processes']>;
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
                  <tr key={process.process_seq} className={DATA_ROW}>
                    <th
                      scope="row"
                      className={`${DATA_TD} min-w-28 max-w-48 break-all text-left font-normal`}
                    >
                      {process.comm || 'Unknown'}
                    </th>
                    <td className={figure}>{process.pid}</td>
                    <td className={DATA_TD}>
                      {process.tool_call_seqs.join(', ') || (
                        <span className={EMPTY_VALUE}>Unattributed</span>
                      )}
                    </td>
                    <td className={figure}>
                      <Figure value={formatCpu(process.cpu_usec)} />
                    </td>
                    <td className={figure}>
                      <Figure value={formatBytes(process.mem_peak_bytes)} />
                    </td>
                    <td className={figure}>
                      <Figure value={formatBytes(process.io_read_bytes)} /> /{' '}
                      <Figure value={formatBytes(process.io_write_bytes)} />
                    </td>
                    <td className={DATA_TD}>
                      {process.observed_exit ? (
                        (process.exit_code ?? UNAVAILABLE)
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

/** What the sampler read for the whole sandbox while the turn ran. */
function WholeTurnSamples({ resources }: { resources: AttemptResourcesApi }) {
  const sampled = resources.coverage > 0 && resources.sample_count > 0;
  const incomplete = resources.coverage < 0.9;
  return (
    <div>
      <h3 className={SECTION_HEADING}>Whole-turn samples</h3>
      {sampled ? (
        <>
          <p className={incomplete ? CAVEAT : FINE_PRINT}>
            {Math.round(resources.coverage * 100)}% of the turn sampled · {resources.sample_count}{' '}
            samples{incomplete ? ' · Incomplete' : ''}
          </p>
          <div className="mt-4">
            <StatStrip label="Whole-turn samples">
              {[
                ['CPU', formatCpu(resources.cpu_usec)],
                ['Peak memory', formatBytes(resources.mem_peak_bytes)],
                ['Read', formatBytes(resources.io_read_bytes)],
                ['Write', formatBytes(resources.io_write_bytes)],
              ].map(([label, value]) => (
                <Stat
                  key={label}
                  label={label}
                  value={
                    value ?? (
                      <span className={`text-sm font-normal tracking-normal ${EMPTY_VALUE}`}>
                        {UNAVAILABLE}
                      </span>
                    )
                  }
                />
              ))}
            </StatStrip>
          </div>
        </>
      ) : (
        <p className={FINE_PRINT}>
          Unavailable — whole-sandbox totals were not collected for this turn. Tool and process
          values cannot substitute for them.
        </p>
      )}
    </div>
  );
}
