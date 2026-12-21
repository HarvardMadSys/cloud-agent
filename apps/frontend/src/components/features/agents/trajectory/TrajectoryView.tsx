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
import { executionSteps, filterSteps } from './trajectoryStepText';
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
import { TrajectoryOverviewCard } from './TrajectoryOverviewCard';
import { TrajectoryStepRow } from './TrajectoryStepRow';
import {
  deriveTimeline,
  focusKeys,
  hasRecordedTiming,
  type DomainRange,
  type TimelineMode,
} from './trajectoryTimeline';
import type { InheritedSteps } from '../fork/forkLineage';
import { TrajectoryForkDivider } from '../fork/ForkParent';
import { trajectoryRows } from './trajectoryRows';
import { DownloadIcon, saveTaskLog } from './taskLog';

const EMPTY_TIMING_JOBS: AgentJobApi[] = [];
const EMPTY_SUBAGENT_OPTIONS: readonly { value: string; label: string }[] = [];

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
        {list.rows.map((row) => (
          <Fragment key={row.step.key}>
            {row.dividerBefore ? divider : null}
            <TrajectoryStepRow
              row={row}
              open={selectedKey === row.step.key}
              inspectorOpen={selectedKey !== null}
              range={
                focused === null ? undefined : focused.has(row.step.key) ? 'inside' : 'outside'
              }
              onSelect={onSelectStep}
              onOpenRun={onOpenRun}
            />
          </Fragment>
        ))}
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
