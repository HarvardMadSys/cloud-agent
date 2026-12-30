'use client';

// The trajectory: what the conversation's turns did, as steps a reader can inspect. What is no step
// is listed per turn in Run details.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { isLiveRunState } from '../runState';
import { MovingList } from './MovingList';
import { NewSteps } from './NewSteps';
import type { TrajectoryStep } from './trajectorySteps';
import { executionSteps, filterSteps, listedSteps } from './trajectoryStepText';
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
import { saveTaskLog } from '@/components/features/agents/taskLog';
import {
  runningRow,
  TrajectoryLiveRow,
  trajectoryLiveStatus,
  type TrajectoryLive,
} from './TrajectoryLiveRow';
import { TrajectoryToolbar } from './TrajectoryToolbar';
import { useTrajectoryScroll } from './useTrajectoryScroll';
import '@/lib/i18n/dictionaries/trajectory';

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
  jobId,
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
  incomplete = false,
  outputs,
  onOpenFile,
  singleKeys = true,
}: {
  /** The turn on the page. */
  jobId: string;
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
   * A fork's inherited steps, which `steps` starts with: drawn faded, above a divider that says
   * where the fork came from.
   */
  inherited?: InheritedSteps;
  /** The newest run: while it goes on, the list ends with what it is doing. */
  live?: TrajectoryLive;
  loading?: boolean;
  /** Some of what was done could not be read. */
  incomplete?: boolean;
  /** The outputs each settled run recorded, by job id. */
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
  const searchRef = useRef<HTMLInputElement>(null);
  const steps = useMemo(() => executionSteps(allSteps), [allSteps]);
  // The list's rows. Unlike the steps, they hold the platform's records without a number.
  const rows = useMemo(() => listedSteps(allSteps), [allSteps]);
  const visible = useMemo(
    () => applyStepFilter(filterSteps(rows, query, t), filter),
    [rows, query, t, filter],
  );
  const counts = useMemo(() => filterCounts(rows), [rows]);
  const { shown, context } = useMemo(() => withContext(rows, visible), [rows, visible]);
  const visibleSteps = useMemo(() => executionSteps(visible), [visible]);
  const narrowing = narrowingOf(query, filter);
  const narrowed = narrowing !== null;
  const planView = usePlanView({
    steps,
    rows,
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
    steps: rows,
    shown: drawn,
    reached: shown,
    listed: visibleSteps,
    narrowing,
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

  // The selected row must end up on screen once, wherever the selection came from. `drawn` is a
  // dependency only so a row the search was hiding is reached when it comes back.
  const scrolledKey = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedKey) {
      scrolledKey.current = null;
      return;
    }
    if (scrolledKey.current === selectedKey) return;
    const node = document.querySelector<HTMLElement>(`[data-step-key="${escapeKey(selectedKey)}"]`);
    // A search is hiding it: leave the record unset so the row is still reached later.
    if (!node) return;
    bringIntoView(node);
    scrolledKey.current = selectedKey;
  }, [selectedKey, drawn, bringIntoView]);

  // The first step inside an interval selected on the picture comes into view. Only a newly
  // committed interval moves the list, not an event arriving over SSE.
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
    // Hidden by the search: leave the interval unhandled so its first row is still reached later.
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
  // Rows are memoised, so they get one callback, which reads the latest state through this ref.
  const latestSelect = useRef(select);
  latestSelect.current = select;
  const selectRow = useCallback((key: string) => latestSelect.current(key), []);

  /** Read the interval chosen on the overview, from its first step. */
  function readRange(next: DomainRange | null) {
    setRange(next);
    const keys = next && focusKeys(model, next);
    const first = keys && steps.find((step) => keys.has(step.key));
    if (first) folds.reveal(first.key);
  }

  const toggleFilter = (next: StepFilter) => onFilterChange(filter === next ? null : next);
  const keyTargets: TrajectoryKeyTargets = {
    all: rows,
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

  const download = useAction();
  async function downloadLog() {
    try {
      await saveTaskLog(jobId, 'task-log.ndjson', t);
    } catch (cause) {
      toast.error(say(t, failure(cause, 'taskActions.downloadLogFailed')));
    }
  }

  if (allSteps.length === 0 && !subagentFilter && !inherited) {
    return (
      <>
        <p className="py-8 text-center text-[13px] text-secondary">
          {t(incomplete ? 'runDetails.recordsUnread' : 'trajectory.noRecords')}
        </p>
        {liveRow}
      </>
    );
  }

  return (
    // Without `space-y-*`, here and around it: that rule has the browser work out the style of
    // every row again when one is put among them. Without scroll anchoring: `useTrajectoryScroll`
    // holds the reader's place, and on a phone the browser would add a scroll of its own.
    <section
      ref={scroll.sectionRef}
      aria-label={t('trajectory.region')}
      className="[overflow-anchor:none]"
    >
      <div
        className="sticky top-0 z-10 space-y-1.5 pb-1.5"
        data-trajectory-header=""
        data-testid="trajectory-overview-toolbar"
      >
        <TrajectoryOverviewCard
          stepCount={steps.length}
          onFold={onFold}
          overview={{
            model,
            mode,
            onModeChange: (next) => {
              if (next === mode) return;
              setMode(next);
              // The projections count operations and milliseconds, so an interval must not survive
              // the switch.
              setRange(null);
            },
            compressed,
            onCompressedChange: (next) => {
              setCompressed(next);
              // Compressing moves every span after a gap, so an earlier interval no longer covers
              // the same steps.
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
          total={focused ? steps.length : rows.length}
          inRange={focused?.size ?? null}
          onClearRange={() => setRange(null)}
          subagents={subagents}
          subagentFilter={subagentFilter}
          onSubagentFilterChange={onSubagentFilterChange}
          onDownload={() => void download.run(downloadLog)}
          downloading={download.busy}
          onShowKeys={() => setKeysOpen(true)}
        />
        {/* Its own element, to follow the toolbar when the overview opens (`glideGround`). */}
        <div data-header-ground="" className="absolute inset-0 -z-10 !m-0 origin-top bg-surface" />
      </div>
      <TrajectoryKeysDialog
        open={keysOpen}
        singleKeys={singleKeys}
        onClose={() => setKeysOpen(false)}
      />

      {/* A container, so a list the open inspector narrows gives its durations' room to the
          summaries. */}
      <div className="mt-1.5 [container-type:inline-size]">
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
            onSelect={selectRow}
            onOpenRun={onOpenRun}
          />
          {planView.dividerAfter ? divider : null}
          {visible.length === 0 ? (
            <p data-list-row="" className="px-3 py-6 text-center text-[12px] text-secondary">
              {emptyListNote(t, { total: rows.length, subagentFilter, query })}
            </p>
          ) : null}
          {liveRow}
        </MovingList>
      </div>
      <NewSteps count={scroll.newSteps} dockHeight={scroll.dockHeight} onGo={goToEnd} />
    </section>
  );
}
