import { useMemo, useRef } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/api/agents/spans';
import { attemptsOf } from '@/lib/trajectory/trajectory';
import { subagentRows } from '../adapt/turnRows';
import type { OverviewSubagent } from '../conversation/activityOverview';
import type { SubagentRecord } from '../conversation/SubagentPane';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentEvent } from '../types';

/** Where the call that started a subagent is, and the subagent's threads if the runtime has any. */
function startOf({ sourceEvent, activity }: OverviewSubagent) {
  const [attemptId, call] = (sourceEvent.spanId ?? '').split(':').map(Number);
  return { key: sourceEvent.spanId, attemptId, call, threads: activity.targets };
}

function threadOf({ spans }: TrajectoryStep): string | undefined {
  const threads = spans.map(({ data }) => data.agent_thread_id);
  return threads.find((thread) => typeof thread === 'string');
}

/** The trajectory narrowed to one subagent: the call that started it, then what it did. */
export function subagentSteps(steps: TrajectoryStep[], agent: OverviewSubagent): TrajectoryStep[] {
  const { key, attemptId, threads } = startOf(agent);
  return steps.filter((step) => {
    const thread = threads.length > 0 ? threadOf(step) : undefined;
    return (
      step.key === key ||
      (thread === undefined
        ? step.delegationParentKey === key
        : step.attemptId === attemptId && threads.includes(thread))
    );
  });
}

const NO_EVENTS: AgentEvent[] = [];

function sameRows(left: readonly AgentEvent[], right: readonly AgentEvent[]): boolean {
  return left.length === right.length && left.every((row, index) => row === right[index]);
}

/**
 * The given subagents' transcripts. One that gained nothing keeps its list, so what a subagent does
 * draws one box again. Nothing is read while `enabled` is false.
 */
export function useSubagentTranscripts({
  enabled,
  trajectory,
  jobId,
  subagents,
  threadJobs,
}: {
  enabled: boolean;
  trajectory: Trajectory;
  jobId: string;
  subagents: readonly OverviewSubagent[];
  threadJobs: readonly AgentJobApi[];
}): SubagentRecord[] {
  const known = useRef(new Map<string, AgentEvent[]>());
  return useMemo(() => {
    const turn = threadJobs.find((job) => job.id === jobId);
    const records = (enabled ? subagents : []).map((agent) => {
      const { attemptId, ...start } = startOf(agent);
      const attempt = attemptsOf(trajectory, jobId).find((one) => one.attempt_id === attemptId);
      const rows = attempt ? subagentRows(attempt, start, turn) : NO_EVENTS;
      const held = known.current.get(agent.key);
      return { agent, events: held && sameRows(held, rows) ? held : rows };
    });
    known.current = new Map(records.map(({ agent, events }) => [agent.key, events]));
    return records;
  }, [enabled, trajectory, jobId, subagents, threadJobs]);
}
