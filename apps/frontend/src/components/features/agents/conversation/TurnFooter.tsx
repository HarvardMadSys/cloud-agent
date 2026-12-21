'use client';

// The per-turn account: how long it took and what it consumed on a machine
// its owner cannot see.
//
// Two rules run through every line of this file, both from the observability
// design's §11, and both are the reason it is worth showing numbers at all:
//
//   1. A number we did not measure is never rendered as a number. Current
//      shared turns do not assign whole-container totals to one member; older
//      sampled rows use `coverage`, and incomplete values remain floors.
//   2. Timings derived from message arrival are labelled approximate. A tool
//      row's window starts after the model has produced the call and brackets
//      execution with platform event-processing delay until per-call
//      boundaries land.

import { Fragment, useMemo, type ReactElement, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { formatBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import type {
  AgentEvent,
  AgentJob,
  ProcessObservation,
  ToolCallResources,
  TurnResources,
} from '../types';
import { callFailed } from './ToolCallChip';
import { useFooterControls, type FooterDisclosure } from './useFooterDisclosure';

/** One tool call's derived window, paired from the event stream. */
interface ToolTiming {
  tool: string;
  detail: string;
  ms: number | null;
  isError: boolean;
  /** Joins this row to the host's measurement of the same call, when there is one. */
  toolUseId: string | null;
}

/**
 * Time each tool call in one attempt.
 *
 * The window normally arrives already resolved on the `tool_use` row: the
 * adapter folds a result into its call and keeps the span there, because by
 * the time anything downstream sees the stream the result row is gone. The
 * pairing below is the fallback for rows that were never folded — a call
 * whose payload carried its own output, or a stream that ended mid-call.
 *
 * Message-level by construction: the window opens when the platform parses
 * the model's call, not when the sandbox begins running it, so it brackets
 * execution with platform delay on either side. Unpaired calls keep their row
 * with a null duration rather than being dropped — a call that never returned
 * is exactly what a reader is looking for.
 */
export function toolTimings(events: AgentEvent[], attemptNo?: number): ToolTiming[] {
  const scoped =
    attemptNo === undefined
      ? events
      : events.filter((event) => event.attemptNo === undefined || event.attemptNo === attemptNo);
  // Results that survived folding, keyed within their own attempt: a retried
  // turn repeats its tool ids, and pairing on the bare id would time a call
  // against a different attempt's result.
  const results = new Map<string, { at: string | null; isError: boolean; cancelled: boolean }>();
  for (const event of scoped) {
    if (event.kind === 'tool_result' && event.toolUseId) {
      results.set(`${event.attemptNo ?? ''}:${event.toolUseId}`, {
        at: event.at ?? null,
        isError: event.isError,
        cancelled: event.cancelled === true,
      });
    }
  }
  const timings: ToolTiming[] = [];
  for (const event of scoped) {
    if (event.kind !== 'tool_use') continue;
    // The common case: the adapter folded this call's result into the row and
    // resolved the window there, because the result row no longer exists by
    // the time anything downstream sees the stream.
    const result = event.id ? results.get(`${event.attemptNo ?? ''}:${event.id}`) : undefined;
    let ms = event.durationMs ?? null;
    if (ms === null) {
      const start = event.at ? Date.parse(event.at) : NaN;
      const end = result?.at ? Date.parse(result.at) : NaN;
      ms = Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : null;
    }
    timings.push({
      tool: event.tool,
      detail: event.detail,
      ms,
      toolUseId: event.id ?? null,
      // Both sources: folding moves the flag onto the call's own row, while
      // a row that was never folded still has its result standing beside it.
      // A call that was stopped or cancelled did not fail, whatever its result says.
      isError:
        callFailed(event) ||
        (result?.isError === true && !result.cancelled && event.resultState !== 'cancelled'),
    });
  }
  return timings;
}

/**
 * How many tool calls one attempt made, as the line says it. The rows above
 * keep every record, but the Trajectory merges a call id recorded twice in one
 * attempt into one step, and the task line counts those steps, so a repeated
 * id is one call here too. A call with no id stays a call of its own.
 */
export function toolCallCount(events: AgentEvent[], attemptNo?: number): number {
  const seen = new Set<string>();
  let count = 0;
  for (const event of events) {
    if (event.kind !== 'tool_use') continue;
    if (attemptNo !== undefined && event.attemptNo !== undefined && event.attemptNo !== attemptNo)
      continue;
    if (event.id) {
      const identity = `${event.attemptNo ?? ''}:${event.id}`;
      if (seen.has(identity)) continue;
      seen.add(identity);
    }
    count += 1;
  }
  return count;
}

/**
 * A translated sentence with nodes in its placeholders, so each number keeps
 * its own element, and its style, wherever the language puts it.
 */
function withNodes(sentence: string, nodes: Record<string, ReactNode>): ReactNode[] {
  return sentence
    .split(/\{(\w+)\}/)
    .map((part, index) => (index % 2 ? <Fragment key={index}>{nodes[part]}</Fragment> : part));
}

/** The measured stats, in display order, skipping anything unmeasured. */
function resourceStats(
  resources: TurnResources,
  t: Translator,
): { label: string; value: string }[] {
  const net =
    formatBytes(resources.netRxBytes) || formatBytes(resources.netTxBytes)
      ? `↓${formatBytes(resources.netRxBytes) ?? '—'} ↑${formatBytes(resources.netTxBytes) ?? '—'}`
      : null;
  // Disk is deliberately absent. The counter behind it is block io, and a
  // container that wrote a known 64MiB and called `sync` reported that
  // exactly on one run and zero on the next — the write absorbed above the
  // block layer, never reaching the counter (pinned in
  // tests/external/test_resource_sampler_live.py). A reader shown `disk w0B`
  // concludes the sandbox wrote nothing, which is the one thing this number
  // cannot say, and there is no way to tell the two cases apart at read
  // time. It is still recorded; it is no longer presented as a measurement.
  return [
    { label: 'CPU', value: formatCpu(resources.cpuUsec) },
    { label: t('turnFooter.peakMemory'), value: formatBytes(resources.memPeakBytes) },
    { label: t('turnFooter.network'), value: net },
  ].filter((stat): stat is { label: string; value: string } => Boolean(stat.value));
}

/** A measured cell, or the dash that says nothing was measured here. */
function MeasuredCell({ value, shared }: { value: string | null; shared: boolean }) {
  const t = useT();
  if (value === null) {
    return (
      <span title={t('turnFooter.notAvailable')} className="text-muted">
        —
      </span>
    );
  }
  return (
    <span
      title={shared ? t('turnFooter.shared') : undefined}
      className={shared ? 'text-gray-500 dark:text-gray-400' : undefined}
    >
      {value}
      {shared ? <span className="ml-0.5">*</span> : null}
    </span>
  );
}

/**
 * One call's CPU or memory, from whichever source could actually say.
 *
 * A historical sampler reading is shown when it spanned the call. Otherwise
 * the guest kernel's exit-time accounting of the call's own processes is shown,
 * marked so the reader knows it counts child processes only — work the
 * agent did inside its own resident process is in neither number. A floor,
 * where a process the call may own was left out, is prefixed rather than
 * silently rounded into a total.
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
    <span title={t(partial ? 'turnFooter.accountedPartial' : 'turnFooter.accounted')}>
      {partial ? '≥' : ''}
      {accounted}
      <span className="ml-0.5 text-muted">ᵖ</span>
    </span>
  );
}

/** Read and write bytes as one cell, or the dash when neither was accounted. */
function formatIo(
  read: number | null | undefined,
  write: number | null | undefined,
): string | null {
  const shownRead = formatBytes(read);
  const shownWrite = formatBytes(write);
  if (shownRead === null && shownWrite === null) return null;
  return `r${shownRead ?? '—'} w${shownWrite ?? '—'}`;
}

/**
 * The longest call in the turn, which is as close to "the expensive one" as
 * this measurement gets.
 *
 * Ranking by what a call consumed would be the question a reader actually
 * has, and it is not answerable: almost no call is long enough for the
 * sampler to have measured it, so a CPU ranking would quietly order the
 * handful that were and ignore the rest. Duration is known for every call
 * that returned, so that is what this ranks by — and the label says so
 * rather than implying a cost ranking it did not perform.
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
 * Where the turn's wall clock went.
 *
 * The most explanatory number the footer can carry, and it costs no new
 * measurement: both halves were already recorded. On the production turns
 * this was built against, the sandbox was busy for around one percent of the
 * turn. The remainder was dominated by model work, but this measurement also
 * includes harness and platform overhead and does not pretend to separate it.
 *
 * Tool time is the union of the calls' windows, never their sum, so it can
 * never exceed the turn it belongs to.
 */
function TimeSplit({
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
      {withNodes(t('turnFooter.timeSplit'), {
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

function ToolTimingTable({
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
        // A recorded null means the call never returned. Fall back only when
        // this attempt has no resource row for the call at all.
        ms: recorded ? recorded.durationMs : timing.ms,
      },
      measurement: recorded && recorded.sampleCount >= 2 ? recorded : null,
      processCount: recorded?.processCount ?? 0,
      timingSource: recorded?.timingSource ?? 'message',
      // Exit-time accounting of the call's own processes: present whenever
      // something that belonged to this call alone exited, however short.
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
          {withNodes(t('turnFooter.longestCall'), {
            tool: <span className="text-gray-800 dark:text-gray-200">{longest.tool}</span>,
            duration: <span className="tabular-nums">{formatDuration(longest.ms)}</span>,
          })}
        </p>
      ) : null}
      <div
        role="region"
        aria-label={t('turnFooter.measurements')}
        tabIndex={0}
        className="min-w-0 overflow-x-auto rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
      >
        <table className="w-full min-w-[720px] table-fixed text-[12px]">
          <colgroup>
            <col className="w-24" />
            <col />
            <col className="w-24" />
            <col className="w-24" />
            <col className="w-20" />
            <col className="w-28" />
          </colgroup>
          <thead>
            <tr className="text-left text-gray-500 dark:text-gray-400">
              <th className="py-1 font-medium">{t('turnFooter.col.tool')}</th>
              <th className="py-1 font-medium">{t('turnFooter.col.detail')}</th>
              <th className="py-1 text-right font-medium">{t('turnFooter.col.duration')}</th>
              <th className="py-1 text-right font-medium">{t('turnFooter.col.processes')}</th>
              <th className="py-1 text-right font-medium">CPU</th>
              <th className="py-1 text-right font-medium">{t('turnFooter.col.peakMemory')}</th>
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
                        {t('turnFooter.failed')}
                      </span>
                    ) : null}
                  </td>
                  <td className="max-w-0 py-1 pr-3 align-top font-mono text-gray-500 dark:text-gray-400">
                    <details className="group">
                      <summary
                        className="flex cursor-pointer list-none items-start gap-1 marker:content-none"
                        title={timing.detail}
                      >
                        <span
                          aria-hidden="true"
                          className="shrink-0 text-muted transition-transform group-open:rotate-90"
                        >
                          ›
                        </span>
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
                        ? t('turnFooter.approximate')
                        : undefined
                    }
                  >
                    {formatDuration(timing.ms) ?? t('turnFooter.unfinished')}
                  </td>
                  <td
                    className="py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300"
                    title={
                      !processObservationComplete && processCount > 0
                        ? t('turnFooter.processesFloor')
                        : undefined
                    }
                  >
                    {processObservationComplete
                      ? processCount
                      : processCount > 0
                        ? `≥${processCount}`
                        : '—'}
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
        <p className="text-[12px] text-gray-500 dark:text-gray-400">{t('turnFooter.truncated')}</p>
      ) : null}
    </div>
  );
}

function ProcessObservationTable({
  processes,
  complete,
}: {
  processes: ProcessObservation[];
  complete: boolean;
}) {
  const t = useT();
  return (
    <div className="mt-3">
      {processes.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-[12px]">
            <thead>
              <tr className="text-left text-gray-500 dark:text-gray-400">
                <th className="py-1 font-medium">{t('turnFooter.col.program')}</th>
                <th className="py-1 text-right font-medium">PID</th>
                <th className="py-1 text-right font-medium">{t('turnFooter.col.started')}</th>
                <th className="py-1 text-right font-medium">{t('turnFooter.col.lifetime')}</th>
                <th className="py-1 text-right font-medium">CPU</th>
                <th className="py-1 text-right font-medium">{t('turnFooter.col.peakMemory')}</th>
                <th className="py-1 text-right font-medium" title={t('turnFooter.ioTitle')}>
                  I/O
                </th>
                <th className="py-1 text-right font-medium">{t('turnFooter.col.exit')}</th>
                <th className="py-1 text-right font-medium" title={t('turnFooter.toolCallsTitle')}>
                  {t('turnFooter.col.toolCalls')}
                </th>
              </tr>
            </thead>
            <tbody>
              {processes.map((process) => (
                <tr
                  key={process.processSeq}
                  className="border-t border-gray-100 dark:border-white/5"
                >
                  <td
                    className="max-w-48 truncate py-1 pr-3 font-mono text-gray-700 dark:text-gray-300"
                    title={process.executable ?? process.comm}
                  >
                    {process.executable ?? process.comm}
                  </td>
                  <td className="py-1 text-right tabular-nums">{process.pid}</td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    +{formatDuration(process.startedOffsetMs)}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatDuration(process.durationMs) ?? t('turnFooter.stillRunning')}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatCpu(process.cpuUsec) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatBytes(process.memPeakBytes) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatIo(process.ioReadBytes, process.ioWriteBytes) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">{process.exitCode ?? '—'}</td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {process.toolCallSeqs.length ? process.toolCallSeqs.join(', ') : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {!complete ? (
        <p className="mt-1 text-[12px] text-amber-700 dark:text-amber-400">
          {t('turnFooter.processesIncomplete')}
        </p>
      ) : null}
    </div>
  );
}

/**
 * Whether the numbers are floors. A sampler that reported at all but covered
 * only part of the window makes every number below a floor. Saying so is the
 * difference between a partial measurement and a wrong one.
 * Warn only when the gap is material. Binding to a container the daemon
 * has not finished creating costs a fraction of a second that no threshold
 * can recover, so a warning at "anything short of perfect" fires on every
 * healthy turn — and a warning that always fires is one nobody reads.
 * Missing a tenth of a turn is worth saying; missing two percent is not.
 */
function partialCoverage(resources: TurnResources | undefined, statCount: number): boolean {
  return Boolean(resources && resources.coverage < 0.9 && statCount > 0);
}

/** The start of a running turn's footer: that it is still going. */
function InProgress() {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 text-gray-700 dark:text-gray-300">
      <span
        aria-hidden="true"
        className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-500 motion-reduce:animate-none"
      />
      {t('turnFooter.inProgress')}
    </span>
  );
}

/**
 * The attempt's own figures, after the words that say they are this run's.
 * The line under the composer gives the whole task's time and tool calls, and
 * both lines are on screen at a turn's end, so each says which it counts.
 */
function RunFigures({ figures }: { figures: ReactElement[] }) {
  const t = useT();
  if (figures.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-1">
      <span className="text-gray-500 dark:text-gray-400">{t('turnFooter.thisRun')}</span>
      {figures.map((figure, index) => (
        // Each figure's own key, so a control keeps its element (and focus)
        // when a figure before it appears.
        <Fragment key={figure.key}>
          {index > 0 ? <span aria-hidden="true">·</span> : null}
          {figure}
        </Fragment>
      ))}
    </span>
  );
}

/** The run's measured figures: how long it took, and the resources a sampler measured. */
function measuredFigures(
  duration: string | null,
  stats: { label: string; value: string }[],
): ReactElement[] {
  const figures = stats.map((stat) => (
    <span key={stat.label} className="tabular-nums">
      <span className="text-gray-500 dark:text-gray-400">{stat.label} </span>
      {stat.value}
    </span>
  ));
  if (duration) {
    figures.unshift(
      <span key="duration" className="tabular-nums">
        {duration}
      </span>,
    );
  }
  return figures;
}

const BOX =
  'rounded-lg border border-gray-200 dark:border-white/10 bg-gray-50/60 dark:bg-gray-900/60 px-3 py-2';
const HEADER = 'flex flex-wrap items-center gap-x-3 gap-y-1 text-gray-600 dark:text-gray-400';

/**
 * How the footer is drawn: one line, which boxes only the details it opens.
 * Once the attempt has settled the line sits above the turn's results; while
 * it runs it is a line of the turn's action row, and says so first, unless the
 * transcript above already ends with the line that says what the agent is
 * doing (`live`).
 */
const FRAMES = {
  settled: {
    section: 'mt-3 text-[12px]',
    header: HEADER,
    lead: null,
  },
  inProgress: {
    section: 'text-[12px]',
    header: `min-h-8 ${HEADER}`,
    lead: <InProgress />,
  },
  live: {
    section: 'text-[12px]',
    header: `min-h-8 ${HEADER}`,
    lead: null,
  },
};

export type TurnFooterVariant = keyof typeof FRAMES;

export function TurnFooter({
  job,
  attemptNo,
  variant = 'settled',
  disclosure,
}: {
  job: AgentJob;
  attemptNo?: number;
  /**
   * `inProgress` while the shown attempt is the one still running. The footer
   * is then a line in the turn's action row (`TurnActionRow`) that says so,
   * whether or not it has counted anything yet. `live` is that line without
   * saying so, while the transcript's status line (`LiveAgentStatus`) says
   * what the agent is doing. `settled` is the line once the attempt has ended.
   */
  variant?: TurnFooterVariant;
  /** What the reader opened, when a parent keeps it across a move (`useFooterDisclosure`). */
  disclosure?: FooterDisclosure;
}) {
  const t = useT();
  const frame = FRAMES[variant];
  const selectedTelemetry =
    attemptNo !== undefined && attemptNo > 0
      ? job.attempts.find((attempt) => attempt.no === attemptNo)?.telemetry
      : job;
  // Scoped to the attempt the reader is looking at: the body above already
  // switches with the attempt picker, and a footer that did not would label
  // one attempt's transcript with another's numbers.
  const timings = useMemo(() => toolTimings(job.events, attemptNo), [job.events, attemptNo]);
  const duration = formatDuration(selectedTelemetry?.durationMs);
  const resources = selectedTelemetry?.resources;
  const stats = resources ? resourceStats(resources, t) : [];
  const processes = resources?.processes ?? [];
  const hasProcessObservation = Boolean(
    resources?.processObserver &&
    (processes.length > 0 || resources.processObservationComplete !== true),
  );
  const hasDetails = timings.length > 0 || hasProcessObservation;
  const partial = partialCoverage(resources, stats.length);
  const controls = useFooterControls(disclosure, hasDetails, partial);
  const { details: open, partial: showPartialDetails } = controls.opened;
  // A running attempt says so before it has anything to count.
  if (!frame.lead && !duration && stats.length === 0 && !hasDetails) return null;
  const callCount = toolCallCount(job.events, attemptNo);
  const calls = t(callCount === 1 ? 'turnFooter.toolCalls.one' : 'turnFooter.toolCalls.other', {
    count: callCount,
  });

  const figures = measuredFigures(duration, stats);
  if (partial) {
    figures.push(
      <button
        key="partial"
        ref={controls.partial}
        type="button"
        onClick={() => controls.toggle('partial')}
        aria-expanded={showPartialDetails}
        className="text-amber-700 dark:text-amber-400 underline-offset-2 hover:underline"
      >
        {t('turnFooter.partial')}
      </button>,
    );
  }
  if (hasDetails) {
    figures.push(
      <button
        key="details"
        ref={controls.details}
        type="button"
        onClick={() => controls.toggle('details')}
        aria-expanded={open}
        className="text-gray-500 dark:text-gray-400 underline-offset-2 hover:text-gray-800 dark:hover:text-gray-200 hover:underline"
      >
        {open ? t('turnFooter.hide') : timings.length > 0 ? calls : t('turnFooter.processDetails')}
      </button>,
    );
  }

  return (
    <section className={frame.section} {...controls.handlers}>
      <div className={frame.header}>
        {frame.lead}
        <RunFigures figures={figures} />
      </div>
      {partial && showPartialDetails ? (
        <p className="mt-1 text-[12px] leading-relaxed text-gray-600 dark:text-gray-400">
          {t('turnFooter.partialDetail', {
            percent: Math.round((resources?.coverage ?? 0) * 100),
          })}
        </p>
      ) : null}
      {open && hasDetails ? (
        <div className={`mt-1 ${BOX}`}>
          {timings.length > 0 ? (
            <>
              <TimeSplit
                durationMs={selectedTelemetry?.durationMs ?? null}
                toolTimeMs={resources?.toolTimeMs ?? null}
              />
              <ToolTimingTable
                timings={timings}
                calls={resources?.toolCalls ?? []}
                truncated={resources?.toolCallsTruncated === true}
                processObservationComplete={resources?.processObservationComplete === true}
              />
            </>
          ) : null}
          {hasProcessObservation && resources ? (
            <ProcessObservationTable
              processes={processes}
              complete={resources.processObservationComplete === true}
            />
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
