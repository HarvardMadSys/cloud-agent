'use client';

// Each tool call of an attempt, with what the host measured of it. A number that was not measured
// is never rendered as one, and a time derived from message arrival is labelled approximate.

import { Fragment, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { formatBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { Span } from '@/lib/api/agents/spans';
import { callDuration, isMeasured, processCount } from '@/lib/trajectory/spans';
import type { ToolTiming } from './toolTimings';

/**
 * A translated sentence with nodes in its placeholders, so each number keeps its own style
 * wherever the language puts it.
 */
function withNodes(sentence: string, nodes: Record<string, ReactNode>): ReactNode[] {
  return sentence
    .split(/\{(\w+)\}/)
    .map((part, index) => (index % 2 ? <Fragment key={index}>{nodes[part]}</Fragment> : part));
}

/**
 * What the call's own processes used, as the guest kernel accounts it when each one exits, or the
 * dash that says nothing was measured. Marked, because it counts child processes only.
 */
function ConsumptionCell({ value, partial }: { value: string | null; partial: boolean }) {
  const t = useT();
  if (value === null) {
    return (
      <span title={t('measurements.notAvailable')} className="text-muted">
        —
      </span>
    );
  }
  return (
    <span title={t(partial ? 'measurements.accountedPartial' : 'measurements.accounted')}>
      {value}
      <span className="ml-0.5 text-muted">ᵖ</span>
    </span>
  );
}

function longestCall(timings: ToolTiming[]): ToolTiming | null {
  let longest: ToolTiming | null = null;
  for (const timing of timings) {
    if (timing.ms === null) continue;
    if (longest === null || timing.ms > (longest.ms ?? -1)) longest = timing;
  }
  return longest;
}

/**
 * Where the turn's wall clock went. Tool time is the union of the calls' windows, so it never
 * exceeds the turn. The remainder includes harness and platform overhead, not only the model.
 */
export function TimeSplit({
  durationMs,
  toolTimeMs,
}: {
  durationMs: number | null | undefined;
  toolTimeMs: number | null | undefined;
}) {
  const t = useT();
  if (durationMs == null || toolTimeMs == null) return null;
  const rest = Math.max(0, durationMs - toolTimeMs);
  return (
    <p className="mb-1.5 text-[12px] text-gray-600 dark:text-gray-400">
      {withNodes(t('measurements.timeSplit'), {
        duration: (
          <span className="tabular-nums" title={t('metric.recordedExecution')}>
            {formatDuration(durationMs)}
          </span>
        ),
        tools: (
          <span
            className="tabular-nums text-gray-800 dark:text-gray-200"
            title={t('metric.usingTools')}
          >
            {formatDuration(toolTimeMs)}
          </span>
        ),
        rest: (
          <span className="tabular-nums" title={t('metric.otherWork')}>
            {formatDuration(rest)}
          </span>
        ),
      })}
    </p>
  );
}

/**
 * Each of `timings` with its span: of two calls with one id, the second has the second span. A span
 * without a length may have been read before its call returned, so the call's records say it then.
 */
function measuredCalls(timings: ToolTiming[], calls: Span[]) {
  const left = [...calls];
  return timings.map((timing) => {
    const next = left.findIndex(({ facts }) => facts.call_id === timing.toolUseId);
    const [call] = next < 0 ? [] : left.splice(next, 1);
    return { ...timing, call, ms: (call && callDuration(call)) ?? timing.ms };
  });
}

export function ToolTimingTable({
  timings,
  calls,
  processes,
  allProcesses,
}: {
  timings: ToolTiming[];
  calls: Span[];
  processes: Span[];
  /** Whether `processes` are all that ran. */
  allProcesses: boolean;
}) {
  const t = useT();
  const rows = measuredCalls(timings, calls);
  const longest = longestCall(rows);

  return (
    <div className="flex flex-col gap-1.5">
      {longest && timings.length > 1 ? (
        <p className="text-[12px] text-gray-600 dark:text-gray-400">
          {withNodes(t('measurements.longestCall'), {
            tool: <span className="text-gray-800 dark:text-gray-200">{longest.tool}</span>,
            duration: <span className="tabular-nums">{formatDuration(longest.ms)}</span>,
          })}
        </p>
      ) : null}
      <div
        role="region"
        aria-label={t('measurements.toolCalls')}
        tabIndex={0}
        className="min-w-0 overflow-x-auto rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      >
        {/* Narrow enough that a phone or the inspector shows Duration and the start of the next
            column, which says that there is more to scroll to. */}
        <table className="w-full min-w-[580px] table-fixed text-[12px]">
          <colgroup>
            <col className="w-24" />
            <col />
            <col className="w-24" />
            <col className="w-24" />
            <col className="w-20" />
            <col className="w-28" />
          </colgroup>
          <thead>
            <tr className="text-left text-secondary">
              <th className="py-1 font-medium">{t('measurements.col.tool')}</th>
              <th className="py-1 font-medium">{t('measurements.col.detail')}</th>
              <th className="py-1 text-right font-medium">{t('measurements.col.duration')}</th>
              <th className="py-1 text-right font-medium">{t('measurements.col.processes')}</th>
              <th className="py-1 text-right font-medium">CPU</th>
              <th className="py-1 text-right font-medium">{t('measurements.col.peakMemory')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ call, ...timing }, index) => {
              const started = call ? processCount(call, processes) : 0;
              const partial = call?.facts.process_resources_partial === true;
              return (
                <tr key={index} className="border-t border-gray-100 dark:border-white/5">
                  <td className="break-words py-1 pr-3 align-top text-gray-800 dark:text-gray-200">
                    {timing.tool}
                    {timing.isError ? (
                      <span className="ml-1 text-status-error">{t('measurements.failed')}</span>
                    ) : null}
                  </td>
                  <td className="max-w-0 py-1 pr-3 align-top font-mono text-secondary">
                    <details className="group">
                      <summary
                        className="flex cursor-pointer list-none items-start gap-1 marker:content-none"
                        title={timing.detail}
                      >
                        <DisclosureChevron className="mt-px text-muted" />
                        <span className="min-w-0 truncate group-open:whitespace-pre-wrap group-open:break-words">
                          {timing.detail}
                        </span>
                      </summary>
                    </details>
                  </td>
                  <td
                    className="py-1 text-right align-top tabular-nums text-gray-700 dark:text-gray-300"
                    title={
                      timing.ms !== null && !(call && isMeasured(call))
                        ? t('measurements.approximate')
                        : undefined
                    }
                  >
                    {formatDuration(timing.ms) ?? t('measurements.unfinished')}
                  </td>
                  <td
                    className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300"
                    title={
                      !allProcesses && started > 0 ? t('measurements.processesFloor') : undefined
                    }
                  >
                    {allProcesses || started > 0 ? started : '—'}
                  </td>
                  <td className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300">
                    <ConsumptionCell value={formatCpu(call?.facts.cpu_usec)} partial={partial} />
                  </td>
                  <td className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300">
                    <ConsumptionCell
                      value={formatBytes(call?.facts.mem_peak_bytes)}
                      partial={partial}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
