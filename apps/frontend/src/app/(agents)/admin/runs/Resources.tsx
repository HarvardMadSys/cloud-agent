'use client';

import type { ReactNode } from 'react';

import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListArea } from '@/components/features/admin/list/ListHead';
import { ListTable, RowLine, type ListColumn } from '@/components/features/admin/list/ListTable';
import { Disclosure } from '@/components/ui/Disclosure';

import { formatBinaryBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { AgentAttemptTelemetryApi, AttemptResourcesApi } from '@/lib/api/agents';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { ReadNotice } from '../ReadNotice';
import { useAdminView } from '../adminKept';
import { attemptResources } from '../reads/activity';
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

const TIMING: Record<string, string> = {
  exact: 'Exact · hooks',
  message: 'Approximate · messages',
};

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
    data: telemetry,
    error,
    loading,
    stale,
    retry,
  } = useAdminRead(useAdminView(attemptResources, jobId, attemptId), refreshKey, onAccessDenied);

  const resources = telemetry?.resources;
  return (
    <>
      <div className="grid gap-x-12 gap-y-9 lg:grid-cols-2">
        {tokens}
        <WholeSandbox resources={resources}>
          <ReadNotice error={error} stale={stale} what="figures" onRetry={retry} className="mb-4" />
          {loading && !telemetry ? <LoadingLine>Loading measurements…</LoadingLine> : null}
          {telemetry && !resources ? (
            <p className={SECTION_TEXT}>Nothing was measured for this turn.</p>
          ) : null}
        </WholeSandbox>
      </div>
      {telemetry && resources ? (
        <>
          <TurnResourceSummary telemetry={telemetry} />
          <ToolCalls resources={resources} />
        </>
      ) : null}
    </>
  );
}

/** The process events the observer lost, after its state, when it lost any. */
function eventsLost(count: number | null | undefined): string {
  return count ? ` · ${countOf(count, 'event', 'events')} lost` : '';
}

const COLLECTION: Record<string, string> = {
  interrupted: 'Collection interrupted',
  collecting: 'Still collecting',
};

/** What the agent and its tools used, with caveats attached to their values. */
function TurnResourceSummary({ telemetry }: { telemetry: AgentAttemptTelemetryApi }) {
  const summary = telemetry.resources?.turn_summary ?? null;
  return (
    <Section
      id="agent-and-tools-heading"
      title="Agent and tools"
      actions={summary ? <Aside>{COLLECTION[summary.state]}</Aside> : null}
    >
      {summary ? (
        <Facts look="columns" label="Agent and tools">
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
      ) : (
        <p className={SECTION_TEXT}>No resource measurements were recorded for this turn.</p>
      )}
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

type Tool = NonNullable<AttemptResourcesApi['tool_calls']>[number];

const FIGURE = {
  folds: 'phone',
  end: true,
  width: 'w-[13%] list-narrow:w-[14%]',
  bones: ['w-10'],
} as const;

const TOOL_COLUMNS: ListColumn<Tool>[] = [
  {
    key: 'tool',
    label: 'Tool',
    cell: (tool) => (
      <>
        <span className="font-medium">{tool.tool_name || 'Tool'}</span>
        <RowLine>
          Call {tool.call_seq}
          {tool.process_resources_partial ? ' · Incomplete' : ''}
        </RowLine>
        <RowLine className="truncate font-mono">
          <span title={tool.tool_use_id}>{tool.tool_use_id}</span>
        </RowLine>
        <RowLine className={PHONE_LINE}>
          CPU <Figure value={formatCpu(tool.process_cpu_usec)} /> · memory{' '}
          <Figure value={formatBinaryBytes(tool.process_mem_peak_bytes)} /> · read{' '}
          <Figure value={formatBinaryBytes(tool.process_io_read_bytes)} /> · written{' '}
          <Figure value={formatBinaryBytes(tool.process_io_write_bytes)} />
        </RowLine>
      </>
    ),
  },
  {
    key: 'time',
    label: 'Time',
    end: true,
    width: 'w-[17%] list-phone:w-[36%]',
    cell: (tool) => (
      <>
        <Figure value={formatDuration(tool.duration_ms)} />
        <RowLine>
          <Figure value={TIMING[tool.timing_source] ?? null} />
        </RowLine>
      </>
    ),
  },
  {
    ...FIGURE,
    key: 'cpu',
    label: 'CPU time',
    cell: (tool) => <Figure value={formatCpu(tool.process_cpu_usec)} />,
  },
  {
    ...FIGURE,
    key: 'memory',
    label: 'Most memory',
    width: 'w-[16%]',
    cell: (tool) => <Figure value={formatBinaryBytes(tool.process_mem_peak_bytes)} />,
  },
  {
    ...FIGURE,
    key: 'read',
    label: 'Read',
    cell: (tool) => <Figure value={formatBinaryBytes(tool.process_io_read_bytes)} />,
  },
  {
    ...FIGURE,
    key: 'written',
    label: 'Written',
    cell: (tool) => <Figure value={formatBinaryBytes(tool.process_io_write_bytes)} />,
  },
];

const toolKey = (tool: Tool) => String(tool.call_seq);

/** How much of the turn's processes was seen, and by what. */
function Observed({ resources }: { resources: AttemptResourcesApi }) {
  if (!resources.process_observer) return <Aside>Process observation unavailable</Aside>;
  const partial =
    !resources.process_observation_complete ||
    Boolean(resources.processes_truncated) ||
    (resources.process_events_lost ?? 0) > 0;
  return (
    <Aside warning={partial}>
      <span title={`Process observer: ${resources.process_observer}`}>
        {partial
          ? `Some processes were not observed${eventsLost(resources.process_events_lost)}; values may be lower bounds`
          : 'All processes observed'}
      </span>
    </Aside>
  );
}

/** The calls, and every process they and the agent started, folded. */
function ToolCalls({ resources }: { resources: AttemptResourcesApi }) {
  return (
    <Section
      id="tool-calls-heading"
      title="Tool calls"
      about="CPU and I/O cover the processes a tool call started that have exited. Memory is the peak of its largest single process, not of all of them together."
      actions={<Observed resources={resources} />}
      ruled={false}
    >
      <ListArea>
        <ListTable
          name="admin:turn:tools"
          label="Tool calls"
          what="tool calls"
          columns={TOOL_COLUMNS}
          rows={resources.tool_calls ?? []}
          rowKey={toolKey}
          loading={false}
          empty="No tool resource measurements recorded."
        />
      </ListArea>
      {resources.tool_calls_truncated && (
        <p className={`mt-2 ${CAVEAT}`}>Tool records are truncated; this is not a complete list.</p>
      )}
      <Processes
        processes={resources.processes ?? []}
        truncated={Boolean(resources.processes_truncated)}
      />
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
  truncated,
}: {
  processes: NonNullable<AttemptResourcesApi['processes']>;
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
                      <Figure value={formatBinaryBytes(process.mem_peak_bytes)} />
                    </td>
                    <td className={figure}>
                      <Figure value={formatBinaryBytes(process.io_read_bytes)} /> /{' '}
                      <Figure value={formatBinaryBytes(process.io_write_bytes)} />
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
function WholeSandbox({
  resources,
  children,
}: {
  resources: AttemptResourcesApi | null | undefined;
  /** What stands over the figures, or in their place. */
  children: ReactNode;
}) {
  const sampled = resources && resources.coverage > 0 && resources.sample_count > 0;
  return (
    <Section
      id="whole-sandbox-heading"
      title="Whole sandbox"
      actions={
        sampled ? (
          <Aside warning={resources.coverage < 0.9}>
            <span title={countOf(resources.sample_count, 'sample', 'samples')}>
              {Math.round(resources.coverage * 100)}% of the turn measured
            </span>
          </Aside>
        ) : null
      }
    >
      {children}
      {sampled ? (
        <Facts label="Whole sandbox">
          {[
            ['CPU time', formatCpu(resources.cpu_usec)],
            ['Most memory', formatBinaryBytes(resources.mem_peak_bytes)],
            ['Read', formatBinaryBytes(resources.io_read_bytes)],
            ['Written', formatBinaryBytes(resources.io_write_bytes)],
          ].map(([label, value]) => (
            <Fact key={label} label={label} tone={value ? 'default' : 'muted'}>
              {value ?? UNAVAILABLE}
            </Fact>
          ))}
        </Facts>
      ) : resources ? (
        <p className={SECTION_TEXT}>Whole-sandbox totals were not collected for this turn.</p>
      ) : null}
    </Section>
  );
}
