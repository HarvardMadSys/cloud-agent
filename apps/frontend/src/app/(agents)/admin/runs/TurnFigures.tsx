import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { finiteMetric, formatDuration, wholeDuration } from '@/lib/metricFormat';
import type { AdminSessionStatistics } from '@/lib/api/adminRuns';
import { LiveText } from '@/lib/liveClock';

import { number } from '../shared';
import { SECTION_TEXT } from './detail';

const UNAVAILABLE = 'Unavailable';

/** A length, with what its figure leaves out set small beside it. */
function length(ms: number | null): { value: string; unit?: string } {
  const value = formatDuration(ms);
  if (value === null) return { value: UNAVAILABLE };
  return { value, unit: wholeDuration(ms)!.slice(value.length + 1) };
}

function estimated(seconds: number | null | undefined) {
  const measured = finiteMetric(seconds);
  return length(measured === null ? null : measured * 1000);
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
function timeTaken(from: string, to: string | null | undefined) {
  if (to === undefined) return length(null);
  const since = (end: number) => length(Math.max(0, end - Date.parse(from)));
  if (to) return since(Date.parse(to));
  return {
    value: <LiveText read={() => since(Date.now()).value} />,
    unit: <LiveText read={() => since(Date.now()).unit ?? ''} />,
  };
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
      ...estimated(statistics?.model_seconds),
      note: 'Estimated',
      description:
        'Estimated time from the agent getting the prompt to its last activity, outside tool intervals, including agent harness overhead. It leaves out startup.',
    },
    {
      label: 'Tool time',
      ...estimated(statistics?.tool_seconds),
      note: 'Estimated',
      description:
        'Estimated from recorded tool calls and results. Overlapping intervals are counted once.',
    },
    {
      label: 'First output',
      ...estimated(statistics?.first_output_seconds),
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
            {...timeTaken(started, finished)}
            words={finished === undefined}
            note={finished === null ? 'So far' : 'With startup'}
          />
        ) : null}
        {shown.map(({ label, value, unit, note, description }) => (
          <Stat
            key={label}
            label={<span title={description}>{label}</span>}
            value={value}
            unit={unit}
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
