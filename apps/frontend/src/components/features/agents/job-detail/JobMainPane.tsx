'use client';

import type { ReactNode } from 'react';
import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { useStaleFade } from '../ReconnectingNotice';
import { SubagentConversation } from '../conversation/SubagentConversation';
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

/**
 * The view of the selected tab, above the composer: Context, the trajectory,
 * the open subagent's conversation, or else the transcript it is given, where
 * each delegating call can open the subagent it started.
 *
 * While the server does not answer, the view shows what the task's last reads
 * returned, so it is dimmed in place. The composer below it is not.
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
  events: (AgentJobEventApi | AgentThreadEventApi)[];
  threadJobs: AgentJobApi[];
  presentation: { mode: TranscriptPresentation };
  subagentView: OpenSubagent;
  transcript: ReactNode;
  /** Where a fork came from: the trajectory starts with its inherited steps. */
  lineage?: ForkLineage | null;
  /** Where the run stands, which the trajectory's last row says. */
  run: RunState;
  /** The page is still reading the conversation's events. */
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
      <SubagentConversation
        agent={openSubagent}
        events={subagentEvents}
        jobId={openSubagentJobId ?? job.id}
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
  // Each view but Context fills the height above the composer, as it did as a
  // child of the column this sits in.
  return (
    <div className={`${tab === 'context' ? '' : 'flex flex-1 flex-col'} min-w-0 ${stale}`}>
      {view}
    </div>
  );
}
