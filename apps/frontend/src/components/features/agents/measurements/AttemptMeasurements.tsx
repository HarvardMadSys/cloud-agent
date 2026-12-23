'use client';

// What the host measured of one attempt, call by call and program by program.

import type { TurnResources } from '../types';
import { ProcessObservationTable } from './ProcessObservationTable';
import { TimeSplit, ToolTimingTable } from './ToolTimingTable';
import type { ToolTiming } from './toolTimings';

/** Whether an observer watched the attempt's processes and has something to say about them. */
export function hasProcessObservation(resources: TurnResources | undefined): boolean {
  return Boolean(
    resources?.processObserver &&
    ((resources.processes?.length ?? 0) > 0 || resources.processObservationComplete !== true),
  );
}

/**
 * Whether the numbers are floors, because the sampler covered only part of the window. Warn only
 * when the gap is material: binding to a starting container always costs a fraction of a second.
 */
export function partialCoverage(resources: TurnResources | undefined, statCount: number): boolean {
  return Boolean(resources && resources.coverage < 0.9 && statCount > 0);
}

/** The share of the window the sampler covered, in whole percent. */
export function coveredPercent(resources: TurnResources | undefined): number {
  return Math.round((resources?.coverage ?? 0) * 100);
}

/** Draws nothing for an attempt that made no call and had no process observed. */
export function AttemptMeasurements({
  timings,
  durationMs,
  resources,
}: {
  timings: ToolTiming[];
  durationMs?: number | null;
  resources: TurnResources | undefined;
}) {
  return (
    <>
      {timings.length > 0 ? (
        <>
          <TimeSplit durationMs={durationMs ?? null} toolTimeMs={resources?.toolTimeMs ?? null} />
          <ToolTimingTable
            timings={timings}
            calls={resources?.toolCalls ?? []}
            truncated={resources?.toolCallsTruncated === true}
            processObservationComplete={resources?.processObservationComplete === true}
          />
        </>
      ) : null}
      {resources && hasProcessObservation(resources) ? (
        <ProcessObservationTable
          processes={resources.processes ?? []}
          complete={resources.processObservationComplete === true}
        />
      ) : null}
    </>
  );
}
