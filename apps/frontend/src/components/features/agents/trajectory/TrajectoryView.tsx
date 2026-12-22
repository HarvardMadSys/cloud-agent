'use client';

// The trajectory: every stored event of the conversation, projected into the
// steps a reader can inspect.
//
// Tool results join their calls; runtime records stay out of the execution
// overview entirely, reachable per turn through Run details. Unknown events
// remain visible; export keeps every row.
// Selecting a row no longer opens an inline panel: the detail goes to the
// right-hand inspector, so the list keeps its place while a step is read.

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { isLiveRunState } from '../runState';
import { MovingList } from './MovingList';
import { NewSteps } from './NewSteps';
import type { TrajectoryStep } from './trajectorySteps';
import { executionSteps, filterSteps } from './trajectoryStepText';
import { copyText } from './StepDetailParts';
import { TrajectoryKeysDialog } from './TrajectoryKeysDialog';
import {
  applyStepFilter,
  emptyListNote,
  filterCounts,
  isStepAnchor,
  stepCopyText,
  withContext,
  type StepFilter,
} from './trajectoryNavigation';
import { useStickyHeight } from './useStickyHeight';
import { useTrajectoryKeys, type TrajectoryKeyTargets } from './useTrajectoryKeys';
import { TrajectoryOverviewCard } from './TrajectoryOverviewCard';
import { TrajectoryList, type RunResults } from './TrajectoryList';
import { narrowingOf, usePlanView, useSectionToggles } from './usePlanView';
import {
  deriveTimeline,
  focusKeys,
  hasRecordedTiming,
  type DomainRange,
  type TimelineMode,
} from './trajectoryTimeline';
import type { InheritedSteps } from '../fork/forkLineage';
import { TrajectoryForkDivider } from '../fork/ForkParent';
import { saveTaskLog } from './taskLog';
import {
  runningRow,
  TrajectoryLiveRow,
  trajectoryLiveStatus,
  type TrajectoryLive,
} from './TrajectoryLiveRow';
import { TrajectoryToolbar } from './TrajectoryToolbar';
import { useTrajectoryScroll } from './useTrajectoryScroll';

const EMPTY_TIMING_JOBS: AgentJobApi[] = [];
const EMPTY_SUBAGENT_OPTIONS: readonly { value: string; label: string }[] = [];

/** A step key as a selector, with or without the CSS API the browser may lack. */
function escapeKey(key: string): string {
  return typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(key)
    : key.replace(/["\\]/g, '\\$&');
}

/** Whether the address names a step, which this view opens on. */
function opensOnStep(): boolean {
  return typeof window !== 'undefined' && isStepAnchor(window.location.hash);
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
  live,
  loading = false,
  outputs,
  onOpenFile,
  singleKeys = true,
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
  /** The newest run: while it goes on, the list ends with what it is doing. */
  live?: TrajectoryLive;
  /** The page is still reading the conversation's events. */
  loading?: boolean;
  /** The outputs each settled run recorded, by job id, and how to open one of its files. */
  outputs?: RunResults['outputs'];
  onOpenFile?: RunResults['onOpenFile'];
  /** The account has keys pressed alone on. */
  singleKeys?: boolean;
}) {
  const t = useT();
  const [mode, setMode] = useState<TimelineMode>('steps');
  const [compressed, setCompressed] = useState(false);
  const [range, setRange] = useState<DomainRange | null>(null);
  const [keysOpen, setKeysOpen] = useState(false);
  const [toolbarRef, toolbarHeight] = useStickyHeight();
  const searchRef = useRef<HTMLInputElement>(null);
  const steps = useMemo(() => executionSteps(allSteps), [allSteps]);
  const visible = useMemo(
    () => applyStepFilter(filterSteps(steps, query, t), filter),
    [steps, query, t, filter],
  );
  const counts = useMemo(() => filterCounts(steps), [steps]);
  const { shown, context } = useMemo(() => withContext(steps, visible), [steps, visible]);
  const narrowing = narrowingOf(query, filter);
  const narrowed = narrowing !== null;
  const planView = usePlanView({
    steps,
    shown,
    context,
    inherited,
    narrowing,
    live,
    loading,
    selectedKey,
    oneAgent: Boolean(subagentFilter),
  });
  const { plan, drawn, folds } = planView;
  // One subagent's list does not say what the whole run is doing: the composer does.
  const status = subagentFilter ? null : trajectoryLiveStatus(live);
  const running = runningRow(status, live, shown, drawn);
  const liveRow = status ? (
    <TrajectoryLiveRow status={status} onStepRow={running !== null} />
  ) : null;
  const scroll = useTrajectoryScroll({
    steps,
    shown: drawn,
    reached: shown,
    listed: visible,
    narrowed,
    selectedKey,
    live: live !== undefined && isLiveRunState(live.run),
    loading,
    source: subagentFilter,
    opensElsewhere: Boolean(focusJobId) || opensOnStep(),
    sectionOf: plan.sectionOf,
    topKey: planView.topKey,
  });
  const { bringIntoView } = scroll;
  const list = useRef<MovingList>(null);
  const onFold = useCallback(() => list.current?.expectFold(), []);
  const { toggle, toggleCurrent, toggleAll } = useSectionToggles(
    planView,
    selectedKey,
    scroll,
    onFold,
  );
  const divider = inherited ? <TrajectoryForkDivider inherited={inherited} /> : null;
  const model = useMemo(() => deriveTimeline(steps, mode, compressed), [steps, mode, compressed]);
  const timed = useMemo(() => hasRecordedTiming(steps), [steps]);
  const searchMatchKeys = useMemo(
    () => (narrowed ? new Set(visible.map((step) => step.key)) : null),
    [narrowed, visible],
  );
  const focused = useMemo(() => (range === null ? null : focusKeys(model, range)), [model, range]);

  useEffect(() => {
    if (!focusJobId) return;
    const node = document.querySelector<HTMLElement>(`[data-turn-job="${focusJobId}"]`);
    if (node) bringIntoView(node);
  }, [focusJobId, bringIntoView]);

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
    bringIntoView(node);
    scrolledKey.current = selectedKey;
  }, [selectedKey, drawn, bringIntoView]);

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
    // row is still reached when the filter stops hiding it. `drawn` is a
    // dependency for exactly that: the query is what brings the row back, and
    // the steps it filters are memoized by the caller.
    if (node === null) return;
    bringIntoView(node);
    scrolledRange.current = range;
  }, [focused, range, steps, drawn, bringIntoView]);

  /** Select a step, opening its section even when it is the selected one already. */
  function select(key: string) {
    if (key === selectedKey) scrolledKey.current = null;
    folds.reveal(key);
    onSelectStep(key);
  }

  /** Read the interval chosen on the overview, from its first step. */
  function readRange(next: DomainRange | null) {
    setRange(next);
    const keys = next && focusKeys(model, next);
    const first = keys && steps.find((step) => keys.has(step.key));
    if (first) folds.reveal(first.key);
  }

  const toggleFilter = (next: StepFilter) => onFilterChange(filter === next ? null : next);
  const keyTargets: TrajectoryKeyTargets = {
    all: steps,
    listed: visible,
    selectedKey,
    onSelectStep: select,
    onSearch: () => {
      searchRef.current?.focus();
      searchRef.current?.select();
    },
    onToggleFilter: toggleFilter,
    onToggleSection: toggleCurrent,
    onToggleSections: toggleAll,
    onCopyStep: (step) => void copyText(stepCopyText(step), t('trajectory.stepRecords'), t),
    onHelp: () => setKeysOpen(true),
  };
  useTrajectoryKeys(keyTargets, singleKeys);

  function goToEnd() {
    const last = visible.at(-1);
    if (last) folds.reveal(last.key);
    scroll.goToEnd();
  }

  function download() {
    saveTaskLog(events, 'task-log.ndjson', t);
  }

  if (allSteps.length === 0 && !subagentFilter && !inherited) {
    return (
      <>
        <p className="py-8 text-center text-[13px] text-secondary">{t('trajectory.noEvents')}</p>
        {liveRow}
      </>
    );
  }

  return (
    <section
      ref={scroll.sectionRef}
      aria-label={t('trajectory.region')}
      className="space-y-1.5"
      style={{ '--trajectory-header': `${toolbarHeight ?? 320}px` } as CSSProperties}
    >
      <div
        ref={toolbarRef}
        className="sticky top-0 z-10 space-y-1.5 bg-white pb-1.5 dark:bg-gray-900"
        data-trajectory-header=""
        data-testid="trajectory-overview-toolbar"
      >
        <TrajectoryOverviewCard
          jobs={jobs}
          stepCount={steps.length}
          onFold={onFold}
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
            onRangeChange: readRange,
            selectedKey,
            searchMatchKeys,
            onSelect: select,
            laneFilter: filter,
            onLaneFilter: onFilterChange,
          }}
        />

        <TrajectoryToolbar
          searchRef={searchRef}
          singleKeys={singleKeys}
          query={query}
          onQueryChange={onQueryChange}
          filter={filter}
          counts={counts}
          onFilterChange={onFilterChange}
          matching={visible.length}
          total={steps.length}
          inRange={focused?.size ?? null}
          onClearRange={() => setRange(null)}
          subagents={subagents}
          subagentFilter={subagentFilter}
          onSubagentFilterChange={onSubagentFilterChange}
          onDownload={download}
          onShowKeys={() => setKeysOpen(true)}
        />
      </div>
      <TrajectoryKeysDialog
        open={keysOpen}
        singleKeys={singleKeys}
        onClose={() => setKeysOpen(false)}
      />

      {/* A container, so a list the open inspector narrows gives its durations'
          room to the summaries rather than cutting both short. */}
      <div className="[container-type:inline-size]">
        <MovingList ref={list} filter={filter}>
          <TrajectoryList
            items={planView.items}
            steps={steps}
            plan={plan}
            results={{ jobs, outputs, onOpenFile }}
            isOpen={folds.isOpen}
            onToggle={toggle}
            onFold={onFold}
            groups={planView.groups}
            liveKey={planView.liveKey}
            narrowed={narrowed}
            selectedKey={selectedKey}
            focused={focused}
            running={running}
            divider={divider}
            onSelect={select}
            onOpenRun={onOpenRun}
          />
          {planView.dividerAfter ? divider : null}
          {visible.length === 0 ? (
            <p data-list-note="" className="px-3 py-6 text-center text-[12px] text-secondary">
              {emptyListNote(t, { total: steps.length, subagentFilter, query })}
            </p>
          ) : null}
          {liveRow}
        </MovingList>
      </div>
      <NewSteps count={scroll.newSteps} dockHeight={scroll.dockHeight} onGo={goToEnd} />
    </section>
  );
}
