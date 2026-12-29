'use client';

// What was measured of one attempt, call by call and program by program.

import type { AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import { processObservation, spansOfKind } from '@/lib/trajectory/spans';
import { ProcessObservationTable } from './ProcessObservationTable';
import { TimeSplit, ToolTimingTable } from './ToolTimingTable';
import type { ToolTiming } from './toolTimings';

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
          <ToolTimingTable {...{ timings, calls, processes }} allProcesses={complete} />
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
