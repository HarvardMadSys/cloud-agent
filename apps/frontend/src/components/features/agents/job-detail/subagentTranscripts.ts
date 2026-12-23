import { useMemo, useRef } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { ownedBySubagent, subagentDisplayEvents } from '../adapt/transcriptFold';
import type { OverviewSubagent } from '../conversation/activityOverview';
import type { SubagentRecord } from '../conversation/SubagentPane';
import type { StoredEvent, TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentEvent } from '../types';

interface EventIndex {
  events: readonly StoredEvent[];
  byId: Map<number, StoredEvent>;
  /** Where the records naming a call or a thread are, in order. */
  byName: Map<string, number[]>;
}

/** One index per stored list, shared by the pane and the open subagent. */
const indexes = new WeakMap<readonly StoredEvent[], EventIndex>();

function eventIndex(events: readonly StoredEvent[]): EventIndex {
  const known = indexes.get(events);
  if (known) return known;
  const index: EventIndex = { events, byId: new Map(), byName: new Map() };
  events.forEach((event, at) => {
    if (!index.byId.has(event.id)) index.byId.set(event.id, event);
    const names = [event.payload?.parent_tool_use_id, event.payload?.agent_thread_id];
    for (const name of new Set(names)) {
      if (typeof name !== 'string' || !name) continue;
      const places = index.byName.get(name);
      if (places) places.push(at);
      else index.byName.set(name, [at]);
    }
  });
  indexes.set(events, index);
  return index;
}

/**
 * Which stored records can be a subagent's, and whom they name as their owner. Codex threads
 * outlive a turn, so only the turn and attempt that started one are read.
 */
function subagentScope(index: EventIndex, jobId: string, agent: OverviewSubagent) {
  const { sourceEventId } = agent.sourceEvent;
  const source = sourceEventId === undefined ? undefined : index.byId.get(sourceEventId);
  return {
    inScope: (event: StoredEvent) =>
      (!('job_id' in event) || event.job_id === jobId) &&
      (!source || event.attempt_id === source.attempt_id),
    owner: { callId: agent.sourceEvent.id, threads: agent.activity.targets },
  };
}

/** The records of one subagent, asking `ownedBySubagent` only of those naming it. */
function subagentSources(index: EventIndex, jobId: string, agent: OverviewSubagent) {
  const { inScope, owner } = subagentScope(index, jobId, agent);
  const places = new Set(
    [owner.callId, ...owner.threads].flatMap((name) => (name && index.byName.get(name)) || []),
  );
  const sources = [...places]
    .sort((a, b) => a - b)
    .map((at) => index.events[at])
    .filter((event) => inScope(event) && ownedBySubagent(event.payload, owner));
  return { sources, owner };
}

/** The trajectory narrowed to one subagent: the call that started it, then what it recorded. */
export function subagentSteps(
  steps: TrajectoryStep[],
  events: readonly StoredEvent[],
  jobId: string,
  agent: OverviewSubagent,
): TrajectoryStep[] {
  const { inScope, owner } = subagentScope(eventIndex(events), jobId, agent);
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
 * The given subagents' transcripts, each rebuilt only when its own records change, so a streamed
 * event draws one box again. Nothing is read while `enabled` is false.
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
    // Whether a call still waits on its result, or its owner stopped it, depends on the turn.
    const turn = JSON.stringify([
      jobId,
      turnJob?.state,
      turnJob?.current_attempt_id,
      turnJob?.cancel_requested,
    ]);
    const index = eventIndex(events);
    const next = new Map<string, CachedTranscript>();
    const records = subagents.map((agent) => {
      const { sources, owner } = subagentSources(index, jobId, agent);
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
