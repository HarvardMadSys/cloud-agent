'use client';

// Whether the subagent pane shows, what it shows, and which of the transcript's rows it takes over,
// so that a subagent's work is read in one place at a time.

import { useCallback, useMemo } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import type { ActivityOverview } from '../conversation/activityOverview';
import { SUBAGENT_PANE_ID, SubagentPane } from '../conversation/SubagentPane';
import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import type { AgentEvent, AgentJob } from '../types';
import { useSubagentTranscripts } from './subagentTranscripts';
import type { JobDetailPanels } from './useJobDetailPanels';

export function useSubagentPane({
  panels,
  overview,
  events,
  threadJobs,
  jobId,
  holdReading,
  activityVisible,
}: {
  panels: JobDetailPanels;
  /** The shown turn's tasks and subagents. */
  overview: ActivityOverview;
  events: readonly StoredEvent[];
  threadJobs: readonly AgentJobApi[];
  /** The shown turn, which started the subagents. */
  jobId: string;
  /** Keeps the reader where they are while rows leave the transcript or come back. */
  holdReading: () => void;
  /** Whether the To-dos and subagents pane has the right-hand region. */
  activityVisible: boolean;
}) {
  const { tab, wideLayout, workspaceOpen, inspector, subagentsOpen } = panels;
  const { setSubagentsOpen, setWorkspaceOpen, setInspector, setActivityOpen } = panels;
  const { subagents } = overview;
  const available = wideLayout && tab === 'chat' && subagents.length > 0;
  const visible =
    available && subagentsOpen && !workspaceOpen && inspector === null && !activityVisible;
  const records = useSubagentTranscripts({
    enabled: visible,
    events,
    jobId,
    subagents,
    threadJobs,
  });
  // A subagent's calls name the call that started it, or, for Codex, its thread.
  const owners = useMemo(
    () =>
      new Set(
        subagents.flatMap((agent) => [
          ...(agent.sourceEvent.id ? [agent.sourceEvent.id] : []),
          ...agent.activity.targets,
        ]),
      ),
    [subagents],
  );
  const inPane = useCallback(
    (event: AgentEvent) =>
      (event.kind === 'tool_use' || event.kind === 'tool_result') &&
      event.parentToolUseId !== undefined &&
      owners.has(event.parentToolUseId),
    [owners],
  );
  const toggle = useCallback(() => {
    holdReading();
    if (visible) {
      setSubagentsOpen(false);
      // Focus goes back to the way in, as it does when the workspace closes.
      window.requestAnimationFrame(() =>
        document
          .querySelector<HTMLButtonElement>(`button[aria-controls="${SUBAGENT_PANE_ID}"]`)
          ?.focus(),
      );
      return;
    }
    setInspector(null);
    setWorkspaceOpen(false);
    setActivityOpen(false);
    setSubagentsOpen(true);
  }, [holdReading, setActivityOpen, setInspector, setSubagentsOpen, setWorkspaceOpen, visible]);
  return {
    /** How many boxes the pane shows, or would; 0 where it cannot show. */
    count: available ? subagents.length : 0,
    visible,
    jobId,
    records,
    /** Whether the stored records are here for a row's details to be read from. */
    inspectable: events.length > 0,
    /** Whether a row of the shown turn is the pane's to show rather than the transcript's. */
    inPane: visible ? inPane : undefined,
    toggle,
  };
}

export type SubagentPaneState = ReturnType<typeof useSubagentPane>;

export function JobSubagentPane({
  state,
  panels,
  turnNo,
  job,
  presentation,
}: {
  state: SubagentPaneState;
  /** The conversation's newest turn. */
  job: AgentJob;
  panels: JobDetailPanels;
  turnNo: number;
  presentation?: TranscriptPresentation;
}) {
  const { subagent, setSubagent, setTab, subagentPane, inspectTranscriptEvent } = panels;
  const { jobId } = state;
  if (!state.visible) return null;
  return (
    <SubagentPane
      pane={subagentPane}
      records={state.records}
      turnNo={turnNo}
      jobId={jobId}
      job={job}
      presentation={presentation}
      openKey={subagent?.jobId === jobId ? subagent.key : null}
      onOpen={(key) => {
        setTab('chat');
        setSubagent({ jobId, key });
      }}
      onClose={state.toggle}
      onInspectEvent={state.inspectable ? inspectTranscriptEvent : undefined}
    />
  );
}
