'use client';

// The trajectory: every stored event of the conversation, projected into the
// steps a reader can inspect.
//
// Tool results join their calls; runtime records stay out of the execution
// overview entirely, reachable per turn through Run details. Unknown events
// remain visible; export keeps every row.
// Selecting a row no longer opens an inline panel: the detail goes to the
// right-hand inspector, so the list keeps its place while a step is read.

import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryStep } from './trajectorySteps';
import { executionSteps, filterSteps, stepDetail, stepLabel } from './trajectoryStepText';
import { taskStepText } from './taskStepText';
import { rowResultText, rowShowsResult, stepReading } from './toolStepReading';
import { ToolCallRowText } from '../conversation/ToolCallReadingView';
import { formatDuration } from '@/lib/metricFormat';
import { copyText } from './StepDetailParts';
import { StepFilterChips } from './TrajectoryFilters';
import { TrajectoryKeysDialog } from './TrajectoryKeysDialog';
import {
  applyStepFilter,
  emptyListNote,
  filterCounts,
  stepCopyText,
  type StepFilter,
} from './trajectoryNavigation';
import { useStickyHeight } from './useStickyHeight';
import { useTrajectoryKeys } from './useTrajectoryKeys';
import { SteerBadge } from './SteerBadge';
import { TrajectoryOverviewCard } from './TrajectoryOverviewCard';
import {
  deriveTimeline,
  focusKeys,
  hasRecordedTiming,
  type DomainRange,
  type TimelineMode,
} from './trajectoryTimeline';
import type { Translator } from '@/lib/i18n/translate';
import type { InheritedSteps } from '../fork/forkLineage';
import { TrajectoryForkDivider } from '../fork/ForkParent';
import { trajectoryRows } from './trajectoryRows';
import { DownloadIcon, saveTaskLog } from './taskLog';

const EMPTY_TIMING_JOBS: AgentJobApi[] = [];
const EMPTY_SUBAGENT_OPTIONS: readonly { value: string; label: string }[] = [];

const ACTOR_TONE: Record<TrajectoryStep['actor'], string> = {
  user: 'bg-sky-50 dark:bg-sky-500/10 text-sky-700 dark:text-sky-400',
  assistant: 'bg-violet-50 dark:bg-violet-500/10 text-violet-700 dark:text-violet-400',
  tool: 'bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-400',
  context: 'bg-emerald-50 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  system: 'bg-gray-100 dark:bg-white/5 text-gray-600 dark:text-gray-400',
  runtime: 'bg-gray-100 dark:bg-white/5 text-gray-600 dark:text-gray-400',
  workspace: 'bg-slate-50 dark:bg-slate-500/10 text-slate-600 dark:text-slate-400',
};

const STATUS_TONE: Partial<Record<TrajectoryStep['status'], string>> = {
  failed: 'text-rose-600 dark:text-rose-400',
  waiting: 'text-amber-600 dark:text-amber-400',
  not_recorded: 'text-muted',
};

/**
 * The state a row ends with: failed, skipped, or still waiting. A run's outcome
 * names the state itself, so its row does not say it twice. A skipped call, such
 * as an edit that had nothing to change, did no harm, so it says so in grey.
 */
function stateNote(step: TrajectoryStep, t: Translator) {
  if (step.runOutcome) return null;
  if (step.status === 'failed') {
    return (
      <span className="shrink-0 text-[12px] text-rose-600 dark:text-rose-400">
        {t('trajectory.failed')}
      </span>
    );
  }
  if (step.status === 'skipped') {
    return <span className="shrink-0 text-[12px] text-muted">{t('trajectory.skipped')}</span>;
  }
  if (step.status !== 'waiting') return null;
  return (
    <span className="shrink-0 text-[12px] text-amber-600 dark:text-amber-400">
      {t(step.kind === 'assistant' ? 'trajectory.generating' : 'trajectory.waiting')}
    </span>
  );
}

/**
 * A row's background. A failed step keeps a red left edge and a light red
 * tint, selected or not, so it stands out from a scan of the list. A run's
 * outcome row has its run's status (`OUTCOME_STATUS`), so only a failed run's
 * row is red; a run that recovered from tool errors is not.
 */
/** A row's duration, which gives way in a narrow list only while the inspector narrows it. */
function durationTone(inspectorOpen: boolean): string {
  return `shrink-0 tabular-nums text-muted ${
    inspectorOpen ? 'hidden [@container(min-width:36rem)]:inline' : ''
  }`;
}

function rowTone(step: TrajectoryStep, open: boolean): string {
  if (step.status !== 'failed') {
    return `hover:bg-gray-50 dark:hover:bg-white/5 ${open ? 'bg-gray-50 dark:bg-gray-950' : ''}`;
  }
  return `shadow-[inset_3px_0_0_0_theme(colors.rose.500)] hover:bg-rose-100/70 dark:hover:bg-rose-500/15 ${
    open ? 'bg-rose-100 dark:bg-rose-500/20' : 'bg-rose-50/70 dark:bg-rose-500/[0.07]'
  }`;
}

/** A step key as a selector, with or without the CSS API the browser may lack. */
function escapeKey(key: string): string {
  return typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(key)
    : key.replace(/["\\]/g, '\\$&');
}

export function TrajectoryView({
  events,
  steps: allSteps,
  query,
  onQueryChange,
  filter,
  onFilterChange,
  selectedKey,
  onSelectStep,
  onOpenRun,
  focusJobId,
  jobs = EMPTY_TIMING_JOBS,
  subagents = EMPTY_SUBAGENT_OPTIONS,
  subagentFilter = '',
  onSubagentFilterChange,
  inherited,
}: {
  events: (AgentJobEventApi | AgentThreadEventApi)[];
  steps: TrajectoryStep[];
  query: string;
  onQueryChange: (value: string) => void;
  /** The filter chip that is on, which the page holds so the inspector can name it. */
  filter: StepFilter | null;
  onFilterChange: (filter: StepFilter | null) => void;
  selectedKey: string | null;
  onSelectStep: (key: string) => void;
  onOpenRun: (jobId: string, turnNo: number) => void;
  /** A turn opened from Chat: bring its header into view without selecting it. */
  focusJobId?: string | null;
  jobs?: AgentJobApi[];
  /** The conversation's subagents; `steps` are already narrowed to the chosen one. */
  subagents?: readonly { value: string; label: string }[];
  /** The chosen subagent's option value, or '' for every agent. */
  subagentFilter?: string;
  onSubagentFilterChange?: (value: string) => void;
  /**
   * A fork's inherited steps, which `steps` starts with: drawn faded, above a
   * divider that says where the fork came from. Absent for a task that is not
   * a fork.
   */
  inherited?: InheritedSteps;
}) {
  const t = useT();
  const [mode, setMode] = useState<TimelineMode>('steps');
  const [compressed, setCompressed] = useState(false);
  const [range, setRange] = useState<DomainRange | null>(null);
  const [keysOpen, setKeysOpen] = useState(false);
  const [toolbarRef, toolbarHeight] = useStickyHeight();
  const steps = useMemo(() => executionSteps(allSteps), [allSteps]);
  const visible = useMemo(
    () => applyStepFilter(filterSteps(steps, query, t), filter),
    [steps, query, t, filter],
  );
  const counts = useMemo(() => filterCounts(steps), [steps]);
  const list = useMemo(() => trajectoryRows(visible, inherited?.steps), [visible, inherited]);
  const divider = inherited ? <TrajectoryForkDivider inherited={inherited} /> : null;
  const model = useMemo(() => deriveTimeline(steps, mode, compressed), [steps, mode, compressed]);
  const timed = useMemo(() => hasRecordedTiming(steps), [steps]);
  const searchMatchKeys = useMemo(
    () =>
      query.trim() === '' && filter === null ? null : new Set(visible.map((step) => step.key)),
    [query, filter, visible],
  );
  const focused = useMemo(() => (range === null ? null : focusKeys(model, range)), [model, range]);

  useEffect(() => {
    if (!focusJobId) return;
    const node = document.querySelector<HTMLElement>(`[data-turn-job="${focusJobId}"]`);
    node?.scrollIntoView?.({ block: 'nearest' });
  }, [focusJobId]);

  // A selection can come from the overview, from a hierarchy link, or from the
  // chat's "View execution"; in every case the row must end up on screen once.
  // The filter is a dependency only so a row the search was hiding is reached
  // when it comes back: a step arriving over SSE must not drag a reader who has
  // scrolled somewhere else back to the selection.
  const scrolledKey = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedKey) {
      scrolledKey.current = null;
      return;
    }
    if (scrolledKey.current === selectedKey) return;
    const node = document.querySelector<HTMLElement>(`[data-step-key="${escapeKey(selectedKey)}"]`);
    // Not in the list right now: a search is hiding it. Leave the record unset
    // so the row is still brought into view if the filter stops hiding it.
    if (!node) return;
    node.scrollIntoView?.({ block: 'nearest' });
    scrolledKey.current = selectedKey;
  }, [selectedKey, visible]);

  // An interval selected on the picture is a reading position in the list: the
  // first step inside it comes into view, and the rows outside it step back.
  // Only a newly committed interval moves the list: an event arriving over SSE
  // rebuilds the focus set and would otherwise pull a reader who has scrolled
  // elsewhere back to an interval they already read.
  const scrolledRange = useRef<DomainRange | null>(null);
  useEffect(() => {
    if (range === null || focused === null || focused.size === 0) {
      scrolledRange.current = null;
      return;
    }
    if (scrolledRange.current === range) return;
    const first = steps.find((step) => focused.has(step.key));
    if (first === undefined) return;
    const node = document.querySelector<HTMLElement>(`[data-step-key="${escapeKey(first.key)}"]`);
    // Hidden by the search right now: leave the interval unhandled so its first
    // row is still reached when the filter stops hiding it. `visible` is a
    // dependency for exactly that: the query is what brings the row back, and
    // the steps it filters are memoized by the caller.
    if (node === null) return;
    node.scrollIntoView?.({ block: 'nearest' });
    scrolledRange.current = range;
  }, [focused, range, steps, visible]);

  useTrajectoryKeys({
    all: steps,
    listed: visible,
    selectedKey,
    onSelectStep,
    onCopyStep: (step) => void copyText(stepCopyText(step), t('trajectory.stepRecords'), t),
    onHelp: () => setKeysOpen(true),
  });

  function download() {
    saveTaskLog(events, 'task-log.ndjson', t);
  }

  if (allSteps.length === 0 && !subagentFilter && !inherited) {
    return (
      <p className="py-8 text-center text-[13px] text-gray-500 dark:text-gray-400">
        {t('trajectory.noEvents')}
      </p>
    );
  }

  return (
    <section
      aria-label={t('trajectory.region')}
      className="space-y-3"
      style={{ '--trajectory-header': `${toolbarHeight ?? 320}px` } as CSSProperties}
    >
      <div
        ref={toolbarRef}
        className="sticky top-0 z-10 space-y-2 bg-white pb-2 dark:bg-gray-900"
        data-testid="trajectory-overview-toolbar"
      >
        <TrajectoryOverviewCard
          jobs={jobs}
          stepCount={steps.length}
          overview={{
            model,
            mode,
            onModeChange: (next) => {
              if (next === mode) return;
              setMode(next);
              // The two projections count different things — operations and
              // milliseconds — so an interval chosen in one means nothing in
              // the other and must not survive the switch.
              setRange(null);
            },
            compressed,
            onCompressedChange: (next) => {
              setCompressed(next);
              // Compressing moves every span after a gap, so an interval
              // chosen before it no longer covers the same steps.
              setRange(null);
            },
            timed,
            range,
            onRangeChange: setRange,
            selectedKey,
            searchMatchKeys,
            onSelect: onSelectStep,
            laneFilter: filter,
            onLaneFilter: onFilterChange,
          }}
        />

        <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
          <input
            type="search"
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder={t('trajectory.search')}
            aria-label={t('trajectory.search')}
            className="ui-input min-w-0 basis-full sm:flex-1 sm:basis-auto"
          />
          {subagents.length > 0 && onSubagentFilterChange ? (
            <Select
              value={subagentFilter}
              onValueChange={onSubagentFilterChange}
              aria-label={t('trajectory.source')}
              className="ui-input min-w-0 max-w-full shrink px-2 py-1.5 text-[12px] sm:max-w-64"
              options={[
                { value: '', label: t('trajectory.allAgents') },
                ...subagents.map(({ value, label }) => ({ value, label })),
              ]}
            />
          ) : null}
          {focused !== null ? (
            <button
              type="button"
              onClick={() => setRange(null)}
              className="shrink-0 rounded-lg border border-gray-200 px-2.5 py-1.5 text-[12px] text-gray-600 transition-colors hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100"
            >
              {t('trajectory.inRange', { count: focused.size, total: steps.length })}
            </button>
          ) : visible.length !== steps.length ? (
            <span className="shrink-0 text-[12px] tabular-nums text-gray-500 dark:text-gray-400">
              {t('trajectory.matching', { count: visible.length, total: steps.length })}
            </span>
          ) : null}
          <button
            type="button"
            onClick={download}
            title={t('trajectory.downloadLogTitle')}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-gray-200 dark:border-white/10 px-2.5 py-1.5 text-[12px] text-gray-600 dark:text-gray-400 transition-colors hover:border-gray-300 dark:hover:border-white/20 hover:text-gray-900 dark:hover:text-gray-100"
          >
            <DownloadIcon />
            {t('taskActions.downloadLog')}
          </button>
        </div>
        <StepFilterChips
          filter={filter}
          counts={counts}
          onChange={onFilterChange}
          onShowKeys={() => setKeysOpen(true)}
        />
      </div>
      <TrajectoryKeysDialog open={keysOpen} onClose={() => setKeysOpen(false)} />

      {/* A container, so a list the open inspector narrows gives its durations'
          room to the summaries rather than cutting both short. */}
      <div className="overflow-hidden rounded-lg border border-gray-200 [container-type:inline-size] dark:border-white/10">
        {list.rows.map((row) => {
          const { step } = row;
          const open = selectedKey === step.key;
          const labelTone = STATUS_TONE[step.status] ?? 'text-gray-800 dark:text-gray-200';
          const outside = focused !== null && !focused.has(step.key);
          const reading = stepReading(step);
          return (
            <Fragment key={step.key}>
              {row.dividerBefore ? divider : null}
              <div
                data-timeline-focus={focused === null ? undefined : outside ? 'outside' : 'inside'}
                className={`border-b border-gray-100 last:border-b-0 dark:border-white/5 ${
                  outside ? 'opacity-25' : ''
                }`}
              >
                {row.startsTurn ? (
                  <div
                    data-turn-job={step.jobId}
                    className={`flex scroll-mt-80 items-center gap-2 bg-gray-50 px-3 py-1 dark:bg-gray-950 ${row.tone}`}
                  >
                    <span className="text-[12px] font-medium uppercase tracking-wide text-muted">
                      {t('turnNavigation.turn', { turn: step.turnNo })}
                    </span>
                    {row.runDetails ? (
                      <button
                        type="button"
                        onClick={() => onOpenRun(step.jobId, step.turnNo)}
                        className="ml-auto rounded px-1.5 py-0.5 text-[12px] text-gray-500 transition-colors hover:bg-white hover:text-gray-900 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-100"
                      >
                        {t('trajectory.runDetails')}
                      </button>
                    ) : null}
                  </div>
                ) : null}
                <button
                  type="button"
                  data-step-key={step.key}
                  data-parent-key={step.parentKey}
                  data-delegation-parent-key={step.delegationParentKey}
                  onClick={() => onSelectStep(step.key)}
                  aria-current={open ? 'true' : undefined}
                  className={`relative flex w-full scroll-mb-52 scroll-mt-[calc(var(--trajectory-header)+0.5rem)] items-baseline gap-2 py-1.5 pl-5 pr-3 text-left text-[12px] transition-colors ${rowTone(step, open)} ${row.tone}`}
                >
                  {step.kind === 'assistant' ? (
                    <span
                      aria-hidden="true"
                      className="absolute left-1 top-4 h-1 w-1 rounded-full bg-gray-400 dark:bg-gray-500"
                    />
                  ) : null}
                  <span className="flex w-[76px] shrink-0 justify-end" data-role-slot>
                    <span
                      className={`inline-flex h-[19px] items-center rounded px-1.5 text-[10px] font-semibold uppercase tracking-wide ${step.actor === 'assistant' ? 'w-full justify-center' : ''} ${ACTOR_TONE[step.actor]}`}
                    >
                      {t(`trajectory.actor.${step.actor}`)}
                    </span>
                  </span>
                  <SteerBadge steer={step.steer} shrinks />
                  {step.delegationParentKey ? (
                    <span
                      className="shrink-0 text-[12px] text-violet-700 dark:text-violet-300"
                      title={t('trajectory.delegatedTitle')}
                    >
                      {t('trajectory.delegated')}
                    </span>
                  ) : null}
                  {step.kind === 'tool' || step.kind === 'event' ? (
                    <span
                      title={step.toolName ?? stepLabel(t, step)}
                      className={`max-w-48 shrink-0 truncate font-medium ${labelTone}`}
                    >
                      {stepLabel(t, step)}
                    </span>
                  ) : null}
                  <span
                    className={`min-w-0 flex-1 truncate ${step.kind === 'tool' || step.kind === 'event' ? 'font-mono text-gray-500 dark:text-gray-400' : 'text-gray-700 dark:text-gray-300'}`}
                  >
                    {reading ? <ToolCallRowText reading={reading} /> : null}
                    {reading ? null : <RowText step={step} />}
                  </span>
                  {rowShowsResult(step, reading) ? (
                    <>
                      <span aria-hidden="true" className="text-muted">
                        →
                      </span>
                      <span className="min-w-0 flex-1 truncate font-mono text-gray-500 dark:text-gray-400">
                        {rowResultText(step, reading) || t('trajectory.noOutput')}
                      </span>
                    </>
                  ) : null}
                  {stateNote(step, t)}
                  {step.timing.durationMs !== null ? (
                    <span data-step-duration className={durationTone(selectedKey !== null)}>
                      {formatDuration(step.timing.durationMs)}
                    </span>
                  ) : null}
                </button>
              </div>
            </Fragment>
          );
        })}
        {list.dividerAfter ? divider : null}
        {visible.length === 0 ? (
          <p className="px-3 py-6 text-center text-[12px] text-gray-500 dark:text-gray-400">
            {emptyListNote(t, { total: steps.length, subagentFilter, query })}
          </p>
        ) : null}
      </div>
    </section>
  );
}

/**
 * A row's words when no call reading draws them: a task call in words, an
 * assistant step that only made calls as a muted note, or the recorded line.
 */
function RowText({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const task = taskStepText(t, step);
  if (task) return <span className="font-sans text-gray-700 dark:text-gray-300">{task}</span>;
  const detail = stepDetail(t, step);
  if (detail) return <>{detail}</>;
  if (step.kind === 'user') return <>{t('trajectory.noText')}</>;
  if (step.kind !== 'assistant') return null;
  const calls = step.toolKeys?.length ?? 0;
  if (calls === 0) {
    return <>{t(step.streaming ? 'trajectory.generatingText' : 'trajectory.noText')}</>;
  }
  return (
    <span className="italic text-muted">
      {t(calls === 1 ? 'trajectory.callsOnly.one' : 'trajectory.callsOnly.other', {
        count: calls,
      })}
    </span>
  );
}
