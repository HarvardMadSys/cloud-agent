import type { AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import type { Span } from '@/lib/api/agents/spans';

import { attemptSummary } from './agentJobs';

/** A span that ended, timed as the agent's output was read, with nothing else known about it. */
export function span(no: number, kind: Span['kind'], fields: Partial<Span> = {}): Span {
  return {
    no,
    kind,
    name: null,
    parent: 0,
    agent: null,
    state: 'done',
    started_at: null,
    duration_ms: null,
    clock: 'read',
    facts: {},
    ...fields,
  };
}

/** The attempt's own span, after an observer saw all its processes unless `facts` say otherwise. */
export function observed(facts: Span['facts'] = {}): Span {
  return span(0, 'attempt', {
    state: 'open',
    facts: {
      process_observer: 'kata-guest-ebpf-v1',
      process_observation_complete: true,
      ...facts,
    },
  });
}

/** An attempt's trajectory, by default from before anything happened in it. */
export function attemptTrajectory(
  attemptId = 1,
  fields: Partial<AgentAttemptTrajectoryApi> = {},
): AgentAttemptTrajectoryApi {
  return {
    ...attemptSummary(attemptId),
    status: 'finished',
    tool_time_ms: null,
    tool_timing_exact: false,
    whole: true,
    spans: [],
    spans_cut: false,
    ...fields,
  };
}
