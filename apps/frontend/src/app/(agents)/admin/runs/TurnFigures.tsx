import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { formatDuration } from '@/lib/metricFormat';
import type { AdminSessionStatistics } from '@/lib/api/adminRuns';
import { LiveText } from '@/lib/liveClock';

import { number } from '../shared';
import { SECTION_TEXT } from './detail';

const UNAVAILABLE = 'Unavailable';

function duration(seconds: number | null | undefined): string {
  return formatDuration(typeof seconds === 'number' ? seconds * 1000 : null) ?? UNAVAILABLE;
}

/** As whole as the task's own Context says it, but for a speed that would then read 0 or 1. */
function speed(rate: number | null | undefined): string {
  if (typeof rate !== 'number' || !Number.isFinite(rate) || rate < 0) return UNAVAILABLE;
  return number(rate < 10 ? Math.round(rate * 10) / 10 : Math.round(rate));
}

/** Whether the turn recorded anything these estimates come from. */
function measured(statistics: AdminSessionStatistics | null): boolean {
  if (!statistics) return false;
  return [
    statistics.model_seconds,
    statistics.tool_seconds,
    statistics.first_output_seconds,
    statistics.output_tokens_per_second,
  ].some((value) => typeof value === 'number');
}

/** From the first run's start to the end of the last, startups included; so far while it runs. */
function TimeTaken({ from, to }: { from: string; to: string | null | undefined }) {
  const took = (end: number) => formatDuration(Math.max(0, end - Date.parse(from))) ?? UNAVAILABLE;
  if (to === undefined) return <>{UNAVAILABLE}</>;
  return to ? <>{took(Date.parse(to))}</> : <LiveText read={() => took(Date.now())} />;
}

/**
 * The turn in five figures, which cover every run of it. A turn with nothing to estimate from,
 * such as one that failed before its agent said anything, gets one line saying so instead of a
 * row of gaps.
 */
export function TurnFigures({
  started,
  finished,
  statistics,
}: {
  started: string | null | undefined;
  /** Null while it runs, undefined where its end was not recorded. */
  finished: string | null | undefined;
  statistics: AdminSessionStatistics | null;
}) {
  const estimates = [
    {
      label: 'Model time',
      value: duration(statistics?.model_seconds),
      note: 'Estimated',
      description: 'Estimated time outside tool intervals, including agent harness overhead.',
    },
    {
      label: 'Tool time',
      value: duration(statistics?.tool_seconds),
      note: 'Estimated',
      description:
        'Estimated from recorded tool calls and results. Overlapping intervals are counted once.',
    },
    {
      label: 'First output',
      value: duration(statistics?.first_output_seconds),
      note: 'After the start',
      description:
        'Time from the turn starting to its first recorded output event, including sandbox, workspace and agent startup and the wait for a whole message block; averaged over runs with a recorded sample when the turn restarted. Not time to first token.',
    },
    {
      label: 'Output speed',
      value: speed(statistics?.output_tokens_per_second),
      note: 'Tokens per second',
      description:
        'Runtime-reported output tokens divided by estimated model time, where both were measured.',
    },
  ];
  const any = measured(statistics);
  const shown = any ? estimates : [];
  if (!started && !any) return null;
  return (
    <div className="flex flex-col gap-3">
      <StatStrip label="Figures">
        {started ? (
          <Stat
            label="Time taken"
            value={<TimeTaken from={started} to={finished} />}
            words={finished === undefined}
            note={finished === null ? 'So far' : 'With startup'}
          />
        ) : null}
        {shown.map(({ label, value, note, description }) => (
          <Stat
            key={label}
            label={<span title={description}>{label}</span>}
            value={value}
            words={value === UNAVAILABLE}
            note={note}
          />
        ))}
      </StatStrip>
      {any ? null : (
        <p className={SECTION_TEXT}>
          The turn recorded no agent activity to estimate its other figures from.
        </p>
      )}
    </div>
  );
}
