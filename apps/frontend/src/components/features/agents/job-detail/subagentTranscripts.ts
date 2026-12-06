// A subagent's own records, read from the conversation's stored stream: for
// the conversation of the one being read in Chat, for the trajectory narrowed
// to it, and for every box of the subagent pane.

import { useMemo, useRef } from 'react';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { ownedBySubagent, subagentDisplayEvents } from '../adapt/transcriptFold';
import type { OverviewSubagent } from '../conversation/activityOverview';
import type { SubagentRecord } from '../conversation/SubagentPane';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentEvent } from '../types';

type StoredEvent = AgentJobEventApi | AgentThreadEventApi;

/**
 * Which stored records can be a subagent's, and whom they name as their owner.
 * Codex threads outlive a turn, so only the turn and attempt that started one
 * are read.
 */
export function subagentScope(
  events: readonly StoredEvent[],
  jobId: string,
  agent: OverviewSubagent,
) {
  const source = events.find((event) => event.id === agent.sourceEvent.sourceEventId);
  return {
    inScope: (event: StoredEvent) =>
      (!('job_id' in event) || event.job_id === jobId) &&
      (!source || event.attempt_id === source.attempt_id),
    owner: { callId: agent.sourceEvent.id, threads: agent.activity.targets },
  };
}

/** One subagent's transcript, as its own conversation reads it. */
export function subagentTranscript(
  events: readonly StoredEvent[],
  jobId: string,
  agent: OverviewSubagent,
  threadJobs: readonly AgentJobApi[],
): AgentEvent[] {
  const { inScope, owner } = subagentScope(events, jobId, agent);
  return subagentDisplayEvents(
    events.filter(inScope),
    owner,
    threadJobs.find((turn) => turn.id === jobId),
  );
}

/** The trajectory narrowed to one subagent: the call that started it, then what it recorded. */
export function subagentSteps(
  steps: TrajectoryStep[],
  events: readonly StoredEvent[],
  jobId: string,
  agent: OverviewSubagent,
): TrajectoryStep[] {
  const { inScope, owner } = subagentScope(events, jobId, agent);
  return steps.filter(
    (step) =>
      step.sourceEvents.some(inScope) &&
      ((step.callId !== undefined && step.callId === owner.callId) ||
        step.sourceEvents.some((event) => ownedBySubagent(event.payload, owner))),
  );
}

interface CachedTranscript {
  sources: readonly StoredEvent[];
  turn: string;
  events: AgentEvent[];
}

/**
 * Every subagent's transcript, kept while its own records are as they were.
 * The stream grows by appending, so a record keeps its identity: a streamed
 * event rebuilds only the transcript of the subagent that recorded it, and
 * every other box is handed the rows it already drew. Nothing is read while
 * `enabled` is false.
 */
export function useSubagentTranscripts({
  enabled,
  events,
  jobId,
  subagents,
  threadJobs,
}: {
  enabled: boolean;
  events: readonly StoredEvent[];
  jobId: string;
  subagents: readonly OverviewSubagent[];
  threadJobs: readonly AgentJobApi[];
}): SubagentRecord[] {
  const cache = useRef(new Map<string, CachedTranscript>());
  return useMemo(() => {
    if (!enabled) return [];
    const turnJob = threadJobs.find((turn) => turn.id === jobId);
    // Whether a call still waits on its result depends on the turn's state.
    const turn = JSON.stringify([jobId, turnJob?.state, turnJob?.current_attempt_id]);
    const next = new Map<string, CachedTranscript>();
    const records = subagents.map((agent) => {
      const { inScope, owner } = subagentScope(events, jobId, agent);
      const sources = events.filter(
        (event) => inScope(event) && ownedBySubagent(event.payload, owner),
      );
      const cached = cache.current.get(agent.key);
      const same =
        cached !== undefined &&
        cached.turn === turn &&
        cached.sources.length === sources.length &&
        cached.sources.every((event, index) => event === sources[index]);
      const transcript = same
        ? cached
        : { sources, turn, events: subagentDisplayEvents(sources, owner, turnJob) };
      next.set(agent.key, transcript);
      return { agent, events: transcript.events };
    });
    cache.current = next;
    return records;
  }, [enabled, events, jobId, subagents, threadJobs]);
}
