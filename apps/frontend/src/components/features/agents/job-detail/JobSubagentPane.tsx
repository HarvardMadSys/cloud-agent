'use client';

// Whether the subagent pane shows, what it shows, and what the rest of the
// page leaves to it while it does: the Tasks and subagents window its
// subagents, and the transcript the calls they made. A subagent's work is read
// in one place at a time.

import { useCallback, useMemo } from 'react';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { ActivityOverview } from '../conversation/activityOverview';
import { SUBAGENT_PANE_ID, SubagentPane } from '../conversation/SubagentPane';
import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import type { AgentEvent } from '../types';
import { useSubagentTranscripts } from './subagentTranscripts';
import type { JobDetailPanels } from './useJobDetailPanels';

export function useSubagentPane({
  panels,
  overview,
  events,
  threadJobs,
  jobId,
  holdReading,
}: {
  panels: JobDetailPanels;
  /** The shown turn's tasks and subagents. */
  overview: ActivityOverview;
  events: readonly (AgentJobEventApi | AgentThreadEventApi)[];
  threadJobs: readonly AgentJobApi[];
  /** The shown turn, which started the subagents. */
  jobId: string;
  /** Keeps the reader where they are while rows leave the transcript or come back. */
  holdReading: () => void;
}) {
  const { tab, wideLayout, workspaceOpen, inspector, subagentsOpen } = panels;
  const { setSubagentsOpen, setWorkspaceOpen, setInspector } = panels;
  const { subagents } = overview;
  // It sits beside Chat, so it needs the width for both; on a narrower screen
  // the Tasks and subagents window lists them. The workspace and the inspector
  // share the right-hand region with it, and take it while they are open.
  const available = wideLayout && tab === 'chat' && subagents.length > 0;
  const visible = available && subagentsOpen && !workspaceOpen && inspector === null;
  const records = useSubagentTranscripts({
    enabled: visible,
    events,
    jobId,
    subagents,
    threadJobs,
  });
  const windowOverview = useMemo(
    () => (visible ? { ...overview, subagents: [] } : overview),
    [overview, visible],
  );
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
    setSubagentsOpen(true);
  }, [holdReading, setInspector, setSubagentsOpen, setWorkspaceOpen, visible]);
  return {
    /** How many boxes the pane shows, or would; 0 where it cannot show. */
    count: available ? subagents.length : 0,
    visible,
    /** The turn that started the subagents. */
    jobId,
    records,
    /** Whether the stored records are here for a row's details to be read from. */
    inspectable: events.length > 0,
    /** The Tasks and subagents window's share: the turn's tasks alone while the pane shows. */
    windowOverview,
    /** Whether a row of the shown turn is the pane's to show rather than the transcript's. */
    inPane: visible ? inPane : undefined,
    toggle,
  };
}

export type SubagentPaneState = ReturnType<typeof useSubagentPane>;

/** The pane, while it shows: the shown turn's subagents, beside Chat. */
export function JobSubagentPane({
  state,
  panels,
  turnNo,
  presentation,
}: {
  state: SubagentPaneState;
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
