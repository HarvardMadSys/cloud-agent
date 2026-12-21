'use client';

import { useCallback, useEffect, useMemo, useRef } from 'react';
import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { subagentStartedBy, turnActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import type { SubagentOfCall } from '../conversation/SubagentSwitch';
import { subagentSteps, subagentTranscript } from './subagentTranscripts';
import { trajectorySubagentOptions } from './trajectorySubagentOptions';
import type { JobDetailPanels, SubagentTarget } from './useJobDetailPanels';

/**
 * The subagent open in Chat, and what reading it changes: Chat shows its
 * conversation instead of the transcript, the trajectory narrows to its steps,
 * and every delegating call in the transcript can open the one it started.
 */
export function useOpenSubagent({
  panels,
  currentTurn,
  historyTurns,
  events,
  threadJobs,
  t,
}: {
  panels: JobDetailPanels;
  currentTurn: ConversationTurnDescription;
  historyTurns: ConversationTurnDescription[];
  events: readonly (AgentJobEventApi | AgentThreadEventApi)[];
  threadJobs: readonly AgentJobApi[];
  t: Translator;
}) {
  const { tab, setTab, subagent, setSubagent, trajectorySteps } = panels;
  // A subagent is named by the turn that started it, so any turn's can be
  // opened. One that is no longer shown — another attempt was selected —
  // returns to the Chat it replaced.
  const turnOf = useCallback(
    (jobId: string) =>
      jobId === currentTurn.jobId ? currentTurn : historyTurns.find((turn) => turn.jobId === jobId),
    [currentTurn, historyTurns],
  );
  const subagentAt = useCallback(
    (target: SubagentTarget | null) => {
      const turn = target === null ? undefined : turnOf(target.jobId);
      return turn === undefined
        ? undefined
        : turnActivityOverview(turn.events).subagents.find((agent) => agent.key === target?.key);
    },
    [turnOf],
  );
  const openSubagent = subagentAt(subagent);
  const openSubagentJobId = openSubagent ? subagent?.jobId : undefined;
  useEffect(() => {
    if (subagent !== null && !openSubagent) setSubagent(null);
  }, [openSubagent, setSubagent, subagent]);
  const subagentEvents = useMemo(
    () =>
      openSubagent && openSubagentJobId
        ? subagentTranscript(events, openSubagentJobId, openSubagent, threadJobs)
        : [],
    [events, openSubagent, openSubagentJobId, threadJobs],
  );
  const showingSubagent = tab === 'chat' && openSubagent !== undefined;
  // Every delegating call reads this through context. It keeps one identity while
  // the run streams, and reads the turns as they are whenever a call's row is drawn.
  const turnOfRef = useRef(turnOf);
  turnOfRef.current = turnOf;
  const subagentOfCall = useCallback<SubagentOfCall>(
    (jobId, event) => {
      const turn = turnOfRef.current(jobId);
      const agent = turn && subagentStartedBy(turnActivityOverview(turn.events), event);
      if (!agent) return undefined;
      return {
        activity: agent.activity,
        open: () => {
          setTab('chat');
          setSubagent({ jobId, key: agent.key });
        },
      };
    },
    [setSubagent, setTab],
  );
  // Every turn's subagents, for narrowing the trajectory to one of them.
  const trajectorySubagents = useMemo(
    () =>
      tab === 'trajectory' ? trajectorySubagentOptions([...historyTurns, currentTurn], t) : [],
    [currentTurn, historyTurns, t, tab],
  );
  // The subagent being read narrows the trajectory to its own steps.
  const shownTrajectorySteps = useMemo(
    () =>
      openSubagent && openSubagentJobId
        ? subagentSteps(trajectorySteps, events, openSubagentJobId, openSubagent)
        : trajectorySteps,
    [events, openSubagent, openSubagentJobId, trajectorySteps],
  );
  return {
    /** The subagent open in Chat, while the turn that started it is shown. */
    openSubagent,
    openSubagentJobId,
    subagentEvents,
    /** Chat shows the open subagent's conversation instead of the transcript. */
    showingSubagent,
    subagentOfCall,
    trajectorySubagents,
    shownTrajectorySteps,
  };
}

export type OpenSubagent = ReturnType<typeof useOpenSubagent>;
