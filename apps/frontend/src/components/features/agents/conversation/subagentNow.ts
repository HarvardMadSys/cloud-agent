import { connectionAgentName } from '@/components/features/agents/models/modelConnectionDisplay';
import type { AgentEvent, AgentJob } from '../types';
import { subagentAtWork, subagentStatus, type OverviewSubagent } from './activityOverview';
import type { LiveStatus } from './LiveAgentStatus';
import { isLiveCall } from './steps/liveSpeaker';

/**
 * What a subagent of turn `jobId` does now, as far as its records tell: the call it waits for, or
 * else only that it runs. Null once it has ended, and outside `job`'s live attempt, where a
 * recorded "running" is long past. `job` is the conversation's newest turn.
 */
export function subagentNow(
  agent: OverviewSubagent,
  events: readonly AgentEvent[],
  jobId: string,
  job: AgentJob | undefined,
): LiveStatus | null {
  if (job?.state !== 'running' || job.id !== jobId) return null;
  if (agent.sourceEvent.attemptNo !== job.attempts.at(-1)?.no) return null;
  const atWork = subagentAtWork(agent);
  // One that ended may have left a call without a result.
  if (!atWork && subagentStatus(agent) !== undefined) return null;
  const waiting = events.flatMap((event) =>
    event.kind === 'tool_use' && event.resultState === 'waiting' ? [event] : [],
  );
  const { liveTool } = job;
  const live = waiting.some((event) => isLiveCall(event, liveTool)) ? liveTool : undefined;
  const newest = waiting.at(-1);
  const tool = live ?? (newest && { call: newest });
  if (!tool && !atWork) return null;
  const startedAt = (tool?.call ?? agent.sourceEvent).at ?? undefined;
  return {
    said: tool ? 'liveStatus.runningTool' : 'step.running',
    agent: connectionAgentName(job.runtime),
    tool,
    startedAt,
    activity: [agent.key, tool?.call.id ?? tool?.call.sourceEventId, startedAt],
  };
}
