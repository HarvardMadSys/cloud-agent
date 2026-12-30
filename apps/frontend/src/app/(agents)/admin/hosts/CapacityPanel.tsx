'use client';

// The load of one server: its latest readings, and its curves.
//
// Pure props: `useCapacityHistory` owns the fetching, the range and the abort logic, and this
// component only draws what it is handed. That split is what makes the four states the curves have
// to distinguish testable one at a time: a skeleton while history loads, a server that measured
// nothing, a curve that is still filling, and a curve whose newest point is stale.

import type { ReactNode } from 'react';

import { utcTime } from '@/components/features/admin/dates';
import { StatusText } from '@/components/ui/StatusText';
import { FormField } from '@/components/ui/FormField';
import type { AgentHostCapacityHistory, CapacityRange } from '@/lib/api/admin';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { Select } from '@/components/ui/Select';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section, SECTION_HEADING } from '@/components/ui/Section';

import { FINE_PRINT } from '../console';
import CapacityChart, { ChartOutline } from './CapacityChart';
import { CAPACITY_RANGES, rangeLabel } from './capacity';
import { type SandboxSummary, reasonLabel } from './sandboxCapacity';

/** The charts in the columns of the facts over them. */
const CHARTS = 'mt-4 grid gap-x-12 gap-y-5 lg:grid-cols-2';

/** The charts' place while their points are read, so that nothing under them moves. */
function ChartsOutline() {
  return (
    <div className={CHARTS}>
      <ChartOutline title="CPU usage (%)">
        <LoadingLine className="text-xs">Loading history…</LoadingLine>
      </ChartOutline>
      <ChartOutline title="Memory usage (%)" />
    </div>
  );
}

interface CapacityPanelProps {
  /** The latest readings. */
  children: ReactNode;
  /** The enrollment whose history this is, or null when it cannot be read. */
  source: string | null;
  /**
   * Every enrollment behind this physical name. One row can be several
   * deployments sharing a machine, and each keeps its own curve: the two are
   * never added and never spliced, so the operator picks which one to read.
   */
  sources: string[];
  onSourceChange: (host: string) => void;
  sandboxes: SandboxSummary;
  stale: boolean;
  range: CapacityRange;
  onRangeChange: (range: CapacityRange) => void;
  history: AgentHostCapacityHistory | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  /** True when the enrollment rotated while this panel was open. */
  restarted: boolean;
}

/**
 * Whether to say where the count of sandboxes comes from: from several sources, not from all of
 * them, or with something to explain. A complete count from one source is among the server's facts.
 * So is the last count of a silent server, and the line over the curves says that it is old.
 */
function needsProvenance(sandboxes: CapacityPanelProps['sandboxes']): boolean {
  const { perSource, reasons, staleOnly, partial, stale, explanation } = sandboxes;
  if (perSource.length > 1 || reasons.length > 0) return true;
  return !staleOnly && (partial || stale || explanation !== null);
}

export default function CapacityPanel({
  children,
  source,
  sources,
  onSourceChange,
  sandboxes,
  stale,
  range,
  onRangeChange,
  history,
  loading,
  error,
  onRetry,
  restarted,
}: CapacityPanelProps) {
  const points = history?.points ?? [];
  // Reasons a source already carries on its own line are not repeated here;
  // what is left is what the panel itself concluded — two sources that cannot
  // be proven to be one Docker host, a duplicated sandbox id.
  const namedBySource = new Set<string>();
  for (const line of sandboxes.perSource) {
    if (line.reason !== null) namedBySource.add(line.reason);
  }
  const panelReasons = sandboxes.reasons.filter((reason) => !namedBySource.has(reason));
  const showSandboxDiagnostics = needsProvenance(sandboxes);

  return (
    <Section
      title="Load"
      actions={
        <SegmentedControl
          kind="pressed"
          label="Time range"
          items={CAPACITY_RANGES.map((option) => ({ value: option, label: rangeLabel(option) }))}
          value={range}
          onChange={onRangeChange}
        />
      }
    >
      {children}
      {/* Which enrollment the curve belongs to, only when there is a choice. A server can be
          several enrollments, and a curve silently mixing them would be a different machine's load
          under this machine's name, so with more than one the administrator picks. With one, its
          name is not information. What is left is the case where no enrollment reports anything at
          all, which the empty charts below cannot state for themselves. */}
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs leading-5 empty:hidden">
        {sources.length > 1 ? (
          <FormField layout="inline" label="Curve source">
            <Select
              value={source ?? ''}
              onValueChange={onSourceChange}
              className="ui-input min-h-9 px-2 py-1 text-xs font-medium text-foreground [@media(pointer:coarse)]:min-h-11"
              options={sources.map((option) => ({ value: option, label: option }))}
            />
          </FormField>
        ) : source === null ? (
          <span className="text-secondary">No enrollment reports capacity for this server.</span>
        ) : null}
      </div>

      {stale && (
        <p className="mt-3 text-xs leading-5 text-status-warning">
          The last observation is stale, so the curve stops before now.
        </p>
      )}
      {restarted && (
        <p className="mt-2 text-xs leading-5 text-status-warning">
          This host re-enrolled, so its history restarts from the new enrollment.
        </p>
      )}

      {error !== null && (
        <RetryNotice
          className="mt-3 text-xs leading-5"
          message={<>History could not be read: {error}</>}
          label="Retry"
          onRetry={onRetry}
        />
      )}

      {source === null ? null : loading && history === null ? (
        <ChartsOutline />
      ) : history === null ? (
        // Nothing to draw. When the read failed, the error above already says
        // so and this would only be a second, vaguer telling of it.
        error === null ? (
          <EmptyState className="mt-4 text-xs leading-5">
            No history is available for this server yet.
          </EmptyState>
        ) : null
      ) : (
        <>
          <div className={CHARTS}>
            <CapacityChart
              metric="cpu"
              title="CPU usage (%)"
              points={points}
              since={history.since}
              until={history.until}
              resolutionSeconds={history.resolution_seconds}
              range={range}
              stale={stale}
            />
            <CapacityChart
              metric="memory"
              title="Memory usage (%)"
              points={points}
              since={history.since}
              until={history.until}
              resolutionSeconds={history.resolution_seconds}
              range={range}
              stale={stale}
            />
          </div>
          {loading && <p className="mt-2 text-xs text-muted">Refreshing history…</p>}
        </>
      )}

      <div hidden={!showSandboxDiagnostics} className="mt-6">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 border-b border-border pb-2">
          <h3 className={SECTION_HEADING}>Sandbox containers</h3>
          {/* Next to the heading, not at the far end of the row: the total is
              what the heading is about, and a figure 900 pixels away reads as
              the next column's. Its own element, so the sentence it holds
              stays one node — the detail separator lives in the layout gap. */}
          <p className="text-xs text-foreground">
            {sandboxes.text}
            {sandboxes.partial && !sandboxes.text.includes('Partial') ? ' · Partial' : ''}
          </p>
        </div>
        {sandboxes.explanation !== null && (
          <p className={`mt-2 ${FINE_PRINT}`}>{sandboxes.explanation}</p>
        )}
        {panelReasons.length > 0 && (
          <ul className="mt-2 space-y-0.5 text-xs leading-5 text-status-warning">
            {panelReasons.map((reason) => (
              <li key={reason}>{reasonLabel(reason)}</li>
            ))}
          </ul>
        )}
        {sandboxes.perSource.length > 0 && (
          // One row per enrollment, columns aligned. As a run of
          // space-separated words on one line, a namespace, a count and a
          // timestamp could not be told apart, and two enrollments read as one
          // sentence.
          <ul className="divide-y divide-border/60 text-xs leading-5">
            {sandboxes.perSource.map((line) => (
              <li key={line.host} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2.5">
                <span className="font-medium text-foreground">{line.host}</span>
                <span className="truncate font-mono text-muted">
                  {line.namespace ?? 'no namespace'}
                </span>
                <span className="ml-auto tabular-nums text-foreground">{line.counts}</span>
                <span className="w-40 text-right tabular-nums text-muted">
                  {line.sampledAt === null ? '' : utcTime(line.sampledAt)}
                </span>
                {line.status !== 'available' && (
                  <StatusText tone="warning">{line.status}</StatusText>
                )}
                {line.reason !== null && (
                  <span className="w-full text-status-warning">{reasonLabel(line.reason)}</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Section>
  );
}
