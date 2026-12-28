'use client';

import { useLayoutEffect, useRef, type ReactNode } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import { scrollerOf } from '@/lib/geometry';
import { useWatchThreadContext } from '../context/threadContextData';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { useStaleFade } from '../ReconnectingNotice';
import { DeferredSubagentConversation } from '../conversation/DeferredSubagentConversation';
import { SubagentLinks } from '../conversation/SubagentSwitch';
import { EventsRead } from '../conversation/useArrivals';
import type { RecordedTurnOutputs } from '../conversation/recordedTurnOutputs';
import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { useForkedTrajectory, type ForkLineage } from '../fork/useForkLineage';
import { ContextView, TrajectoryView } from './LazyPanels';
import type { OpenSubagent } from './useOpenSubagent';
import type { JobDetailPanels } from './useJobDetailPanels';
import { usePreloadedViews } from './viewPreparation';

/**
 * The view of the selected tab, above the composer. While the server does not answer, it is dimmed
 * in place.
 */
export function JobMainPane({
  panels,
  job,
  events,
  threadJobs,
  presentation,
  subagentView,
  transcript,
  lineage = null,
  run,
  eventsLoading,
  recordedOutputs,
  singleKeys,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  events: StoredEvent[];
  threadJobs: AgentJobApi[];
  presentation: { mode: TranscriptPresentation };
  subagentView: OpenSubagent;
  transcript: ReactNode;
  /** Where a fork came from: the trajectory starts with its inherited steps. */
  lineage?: ForkLineage | null;
  run: RunState;
  eventsLoading: boolean;
  /** What each settled run recorded, which the trajectory shows at the run's end. */
  recordedOutputs?: ReadonlyMap<string, RecordedTurnOutputs | null>;
  /** The account has keys pressed alone on. */
  singleKeys?: boolean;
}) {
  const { tab, subagent, setSubagent, inspector, focusJobId, selectStep, openRun } = panels;
  const { trajectoryQuery, setTrajectoryQuery, stepFilter, setStepFilter } = panels;
  const { openSubagent, openSubagentJobId, subagentEvents, subagentOfCall } = subagentView;
  const { trajectorySubagents, shownTrajectorySteps } = subagentView;
  const narrowed = Boolean(openSubagent && subagent);
  const trajectory = useForkedTrajectory(shownTrajectorySteps, lineage, narrowed);
  const stale = useStaleFade();
  usePreloadedViews(!eventsLoading);
  useWatchThreadContext(tab === 'context');
  const pane = useRef<HTMLDivElement>(null);
  // The views share the page's scroller. Chat keeps its own reading position; another view opens at
  // its top, not at Chat's offset, and then goes elsewhere itself (`useTrajectoryScroll`).
  useLayoutEffect(() => {
    if (tab === 'chat' || !pane.current) return;
    const scroller = scrollerOf(pane.current);
    if (scroller) scroller.scrollTop = 0;
  }, [tab]);
  const view =
    tab === 'context' ? (
      <ContextView job={job} onOpenPoint={panels.openContextPoint} onOpenTurn={openRun} />
    ) : tab === 'trajectory' ? (
      <div className="flex-1">
        <TrajectoryView
          events={events}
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
          loading={eventsLoading}
          outputs={recordedOutputs}
          onOpenFile={panels.openRecordedFile}
          singleKeys={singleKeys}
        />
      </div>
    ) : openSubagent ? (
      <DeferredSubagentConversation
        agent={openSubagent}
        events={subagentEvents}
        jobId={openSubagentJobId ?? job.id}
        job={job}
        presentation={presentation.mode}
        onBack={() => setSubagent(null)}
        onInspectEvent={events.length > 0 ? panels.inspectTranscriptEvent : undefined}
      />
    ) : (
      // Rows that appear while the events are still being read are history,
      // which the transcript draws without an entrance.
      <EventsRead.Provider value={!eventsLoading}>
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
