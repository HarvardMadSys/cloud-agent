'use client';

// Each tool call of an attempt, with what the host measured of it. A number that was not measured
// is never rendered as one, and a time derived from message arrival is labelled approximate.

import { Fragment, useMemo, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { formatBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { ToolCallResources } from '../types';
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

/** A measured cell, or the dash that says nothing was measured here. */
function MeasuredCell({ value, shared }: { value: string | null; shared: boolean }) {
  const t = useT();
  if (value === null) {
    return (
      <span title={t('measurements.notAvailable')} className="text-muted">
        —
      </span>
    );
  }
  return (
    <span
      title={shared ? t('measurements.shared') : undefined}
      className={shared ? 'text-secondary' : undefined}
    >
      {value}
      {shared ? <span className="ml-0.5">*</span> : null}
    </span>
  );
}

/**
 * One call's CPU or memory: a sampler reading that spanned the call, else the guest kernel's
 * exit-time accounting of the call's own processes, marked because it counts child processes only.
 */
function ConsumptionCell({
  sampled,
  shared,
  accounted,
  partial,
}: {
  sampled: string | null;
  shared: boolean;
  accounted: string | null;
  partial: boolean;
}) {
  const t = useT();
  if (sampled !== null) {
    return <MeasuredCell value={sampled} shared={shared} />;
  }
  if (accounted === null) {
    return <MeasuredCell value={null} shared={false} />;
  }
  return (
    <span title={t(partial ? 'measurements.accountedPartial' : 'measurements.accounted')}>
      {accounted}
      <span className="ml-0.5 text-muted">ᵖ</span>
    </span>
  );
}

/**
 * The longest call in the turn. Ranking by consumption would order only the few calls long enough
 * to be sampled.
 */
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
  durationMs: number | null;
  toolTimeMs: number | null;
}) {
  const t = useT();
  if (durationMs === null || toolTimeMs === null) return null;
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

export function ToolTimingTable({
  timings,
  calls,
  truncated,
  processObservationComplete,
}: {
  timings: ToolTiming[];
  calls: ToolCallResources[];
  truncated: boolean;
  processObservationComplete: boolean;
}) {
  const t = useT();
  const byId = useMemo(() => {
    const index = new Map<string, ToolCallResources[]>();
    for (const call of calls) {
      const matches = index.get(call.toolUseId) ?? [];
      matches.push(call);
      index.set(call.toolUseId, matches);
    }
    return index;
  }, [calls]);
  const usedById = new Map<string, number>();
  const rows = timings.map((timing) => {
    const matches = timing.toolUseId ? byId.get(timing.toolUseId) : undefined;
    const used = timing.toolUseId ? (usedById.get(timing.toolUseId) ?? 0) : 0;
    const recorded = matches?.[used];
    if (timing.toolUseId && recorded) usedById.set(timing.toolUseId, used + 1);
    return {
      timing: {
        ...timing,
        // A recorded null means the call never returned; fall back only when there is no resource
        // row at all.
        ms: recorded ? recorded.durationMs : timing.ms,
      },
      measurement: recorded && recorded.sampleCount >= 2 ? recorded : null,
      processCount: recorded?.processCount ?? 0,
      timingSource: recorded?.timingSource ?? 'message',
      // Exit-time accounting of the call's own processes, present however short the call.
      accountedCpuUsec: recorded?.processCpuUsec ?? null,
      accountedMemPeakBytes: recorded?.processMemPeakBytes ?? null,
      accountedPartial: recorded?.processResourcesPartial === true,
    };
  });
  const longest = longestCall(rows.map((row) => row.timing));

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
            {rows.map((row, index) => {
              const {
                measurement: call,
                processCount,
                timing,
                timingSource,
                accountedCpuUsec,
                accountedMemPeakBytes,
                accountedPartial,
              } = row;
              return (
                <tr
                  key={`${timing.tool}-${index}`}
                  className="border-t border-gray-100 dark:border-white/5"
                >
                  <td className="break-words py-1 pr-3 align-top text-gray-800 dark:text-gray-200">
                    {timing.tool}
                    {timing.isError ? (
                      <span className="ml-1 text-rose-600 dark:text-rose-400">
                        {t('measurements.failed')}
                      </span>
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
                      timing.ms !== null && timingSource !== 'exact'
                        ? t('measurements.approximate')
                        : undefined
                    }
                  >
                    {formatDuration(timing.ms) ?? t('measurements.unfinished')}
                  </td>
                  <td
                    className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300"
                    title={
                      !processObservationComplete && processCount > 0
                        ? t('measurements.processesFloor')
                        : undefined
                    }
                  >
                    {processObservationComplete || processCount > 0 ? processCount : '—'}
                  </td>
                  <td className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300">
                    <ConsumptionCell
                      sampled={call ? formatCpu(call.cpuUsec) : null}
                      shared={call ? !call.exclusive : false}
                      accounted={formatCpu(accountedCpuUsec)}
                      partial={accountedPartial}
                    />
                  </td>
                  <td className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300">
                    <ConsumptionCell
                      sampled={call ? formatBytes(call.memPeakBytes) : null}
                      shared={call ? !call.exclusive : false}
                      accounted={formatBytes(accountedMemPeakBytes)}
                      partial={accountedPartial}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {truncated ? (
        <p className="text-[12px] text-secondary">{t('measurements.truncated')}</p>
      ) : null}
    </div>
  );
}
