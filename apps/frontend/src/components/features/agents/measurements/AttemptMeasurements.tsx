'use client';

// What was measured of one attempt, call by call and program by program.

import type { AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import { callDuration, processObservation, spansOfKind } from '@/lib/trajectory/spans';
import { spanIdOf } from '../adapt/turnRows';
import { ProcessObservationTable } from './ProcessObservationTable';
import { TimeSplit, ToolTimingTable, type MeasuredCall } from './ToolTimingTable';
import type { ToolTiming } from './toolTimings';

/**
 * Each of `timings` with its span. One without a length may have been read before its call
 * returned, so the call's row says it then.
 */
function measuredCalls(
  timings: ToolTiming[],
  attempt: AgentAttemptTrajectoryApi | undefined,
): MeasuredCall[] {
  const spans = new Map(attempt?.spans.map((span) => [spanIdOf(attempt, span.no), span]));
  return timings.map((timing) => {
    const call = spans.get(timing.spanId ?? '');
    return { ...timing, call, ms: (call && callDuration(call)) ?? timing.ms };
  });
}

/** Draws nothing for an attempt that made no call and had no process observed. */
export function AttemptMeasurements({
  timings,
  attempt,
}: {
  timings: ToolTiming[];
  attempt: AgentAttemptTrajectoryApi | undefined;
}) {
  const calls = spansOfKind(attempt?.spans ?? [], 'tool');
  const processes = spansOfKind(attempt?.spans ?? [], 'process');
  const observation = attempt ? processObservation(attempt) : null;
  const complete = observation?.complete === true;
  return (
    <>
      {timings.length > 0 ? (
        <>
          <TimeSplit durationMs={attempt?.duration_ms} toolTimeMs={attempt?.tool_time_ms} />
          <ToolTimingTable
            rows={measuredCalls(timings, attempt)}
            processes={processes}
            allProcesses={complete}
          />
        </>
      ) : null}
      {observation && (processes.length > 0 || !complete) ? (
        <ProcessObservationTable
          {...{ processes, calls, complete }}
          attemptStartedAt={attempt?.started_at}
        />
      ) : null}
    </>
  );
}
