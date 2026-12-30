'use client';

import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useEscape } from '@/components/ui/escapeLayers';
import { ScrollArea } from '@/components/ui/ScrollArea';
import type { AgentJobApi } from '@/lib/api/agents';
import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import { scrollerOf } from '@/lib/geometry';
import { useWatchThreadContext } from '../context/threadContextData';
import { useStaleFade } from '../ReconnectingNotice';
import { DeferredSubagentConversation } from '../conversation/DeferredSubagentConversation';
import { SubagentLinks } from '../conversation/SubagentSwitch';
import { EventsRead } from '@/components/features/agents/useArrivals';
import type { RecordedTurnOutputs } from '../conversation/recordedTurnOutputs';
import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import { OTHER_DIALOG } from '../pageKeys';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { useForkedTrajectory, type ForkLineage } from '../fork/useForkLineage';
import { VIEW_LABELS } from './HeaderControls';
import { ContextView, TrajectoryView } from './LazyPanels';
import { PART_PAGE, usePartPage } from './narrowSheet';
import type { OpenSubagent } from './useOpenSubagent';
import type { JobDetailPanels, TaskView } from './useJobDetailPanels';
import { usePreloadedViews } from './viewPreparation';

interface JobViewProps {
  panels: JobDetailPanels;
  job: AgentJob;
  threadJobs: AgentJobApi[];
  subagentView: OpenSubagent;
  /** Where a fork came from: the trajectory starts with its inherited steps. */
  lineage?: ForkLineage | null;
  run: RunState;
  loading: boolean;
  /** Some of what was done could not be read. */
  incomplete: boolean;
  /** What each settled run recorded, which the trajectory shows at the run's end. */
  recordedOutputs?: ReadonlyMap<string, RecordedTurnOutputs | null>;
  /** The account has keys pressed alone on. */
  singleKeys?: boolean;
}

/** The trajectory or the context of the task. */
function JobView({
  view,
  panels,
  job,
  threadJobs,
  subagentView,
  lineage = null,
  run,
  loading,
  incomplete,
  recordedOutputs,
  singleKeys,
}: JobViewProps & { view: TaskView }) {
  const { subagent, inspector, focusJobId, selectStep, openRun } = panels;
  const { trajectoryQuery, setTrajectoryQuery, stepFilter, setStepFilter } = panels;
  const { openSubagent, trajectorySubagents, shownTrajectorySteps } = subagentView;
  const narrowed = Boolean(openSubagent && subagent);
  const trajectory = useForkedTrajectory(shownTrajectorySteps, lineage, narrowed);
  useWatchThreadContext(view === 'context');
  return view === 'context' ? (
    <ContextView job={job} onOpenPoint={panels.openContextPoint} onOpenTurn={openRun} />
  ) : (
    <div className="flex-1">
      <TrajectoryView
        jobId={job.id}
        jobs={threadJobs}
        steps={trajectory.steps}
        inherited={trajectory.inherited}
        query={trajectoryQuery}
        onQueryChange={setTrajectoryQuery}
        filter={stepFilter}
        onFilterChange={setStepFilter}
        subagents={trajectorySubagents}
        subagentFilter={
          openSubagent && subagent ? JSON.stringify([subagent.jobId, subagent.key]) : ''
        }
        onSubagentFilterChange={panels.setSubagentFilter}
        selectedKey={inspector?.kind === 'step' ? inspector.stepKey : null}
        onSelectStep={selectStep}
        onOpenRun={openRun}
        focusJobId={focusJobId}
        live={{ job, run }}
        loading={loading}
        incomplete={incomplete}
        outputs={recordedOutputs}
        onOpenFile={panels.openRecordedFile}
        singleKeys={singleKeys}
      />
    </div>
  );
}

/** On a phone, the trajectory or the context as a page over the conversation. */
export function JobViewPage(props: JobViewProps) {
  const t = useT();
  const { partPage, setTab } = props.panels;
  const page = useRef<HTMLDivElement>(null);
  const stale = useStaleFade();
  usePartPage(page, partPage !== null);
  useEscape(partPage !== null, 'pane', ({ target }) => {
    const kept = `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"]`;
    return target instanceof Element && target.closest(kept) ? false : setTab('chat');
  });
  if (!partPage) return null;
  return (
    <div ref={page} data-side-pane="view" data-page="" className={`${PART_PAGE} flex flex-col`}>
      <ScrollArea
        key={partPage}
        label={t(VIEW_LABELS[partPage])}
        className={`flex flex-1 flex-col px-4 pb-[calc(1rem+var(--ui-safe-bottom))] ${stale}`}
      >
        {/* Not the scroller's own padding: the trajectory's toolbar would stick below it. */}
        <div className="flex flex-1 flex-col pt-4">
          <JobView {...props} view={partPage} />
        </div>
      </ScrollArea>
    </div>
  );
}

/**
 * What the page's column shows above the composer: Chat, or on a wider screen than a phone's the
 * view of the selected tab. While the server does not answer, it is dimmed in place.
 */
export function JobMainPane({
  presentation,
  transcript,
  ...views
}: JobViewProps & {
  presentation: { mode: TranscriptPresentation };
  transcript: ReactNode;
}) {
  const { panels, job, subagentView, loading } = views;
  const { column } = panels;
  const { openSubagent, openSubagentJobId, subagentEvents, subagentOfCall } = subagentView;
  const stale = useStaleFade();
  usePreloadedViews(!loading);
  const pane = useRef<HTMLDivElement>(null);
  // The views share the page's scroller. Chat keeps its own reading position; another view opens at
  // its top, not at Chat's offset, and then goes elsewhere itself (`useTrajectoryScroll`).
  useLayoutEffect(() => {
    if (column === 'chat' || !pane.current) return;
    const scroller = scrollerOf(pane.current);
    if (scroller) scroller.scrollTop = 0;
  }, [column]);
  const view =
    column !== 'chat' ? (
      <JobView {...views} view={column} />
    ) : openSubagent ? (
      <DeferredSubagentConversation
        agent={openSubagent}
        events={subagentEvents}
        jobId={openSubagentJobId ?? job.id}
        job={job}
        presentation={presentation.mode}
        onBack={() => panels.setSubagent(null)}
        onInspectCall={panels.inspectCall}
      />
    ) : (
      // Rows that appear while the conversation is still being read are history,
      // which the transcript draws without an entrance.
      <EventsRead.Provider value={!loading}>
        <SubagentLinks.Provider value={subagentOfCall}>{transcript}</SubagentLinks.Provider>
      </EventsRead.Provider>
    );
  // Each view fills the height above the composer, so the composer stays at the
  // bottom while a view loads and under one that is short.
  return (
    <div ref={pane} className={`flex min-w-0 flex-1 flex-col ${stale}`}>
      {view}
    </div>
  );
}
