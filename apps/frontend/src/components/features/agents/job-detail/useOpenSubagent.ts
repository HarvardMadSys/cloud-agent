'use client';

import { useCallback, useEffect, useMemo, useRef } from 'react';
import { useBackCloses } from '@/lib/backCloses';
import type { AgentJobApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import type { AgentEvent } from '../types';
import { subagentStartedBy, turnActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import type { SubagentOfCall } from '../conversation/SubagentSwitch';
import { subagentSteps, useSubagentTranscripts } from './subagentTranscripts';
import { trajectorySubagentOptions } from './trajectorySubagentOptions';
import type { JobDetailPanels, SubagentTarget } from './useJobDetailPanels';

const NO_EVENTS: AgentEvent[] = [];

/**
 * The subagent open in Chat, and what reading it changes: Chat shows its conversation, the
 * trajectory narrows to its steps, and every delegating call can open the one it started.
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
  events: readonly StoredEvent[];
  threadJobs: readonly AgentJobApi[];
  t: Translator;
}) {
  const { tab, column, setTab, subagent, setSubagent, trajectorySteps } = panels;
  // A subagent is named by the turn that started it. One no longer shown, because another attempt
  // was selected, returns to the Chat it replaced.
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
  const open = useMemo(() => (openSubagent ? [openSubagent] : []), [openSubagent]);
  const [record] = useSubagentTranscripts({
    enabled: openSubagentJobId !== undefined,
    events,
    jobId: openSubagentJobId ?? '',
    subagents: open,
    threadJobs,
  });
  const subagentEvents = record?.events ?? NO_EVENTS;
  const showingSubagent = column === 'chat' && openSubagent !== undefined;
  // Under a page over it, that page closes first.
  useBackCloses(showingSubagent && tab === 'chat', () => setSubagent(null));
  // Every delegating call reads this through context, so it keeps one identity while the run
  // streams.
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
