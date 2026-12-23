import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { formatDuration } from '@/lib/metricFormat';
import type { AdminSessionStatistics } from '@/lib/api/adminRuns';
import { Section } from '@/components/ui/Section';

import { EMPTY_VALUE } from '../console';
import { number } from '../shared';
import { SECTION_TEXT } from './detail';

const UNAVAILABLE = 'Unavailable';

function duration(seconds: number | null | undefined): string {
  return formatDuration(typeof seconds === 'number' ? seconds * 1000 : null) ?? UNAVAILABLE;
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

/**
 * Turn-scoped presentation only: the totals cover every run of the turn. A
 * turn with nothing to estimate from, such as one that failed before its
 * agent said anything, gets one line saying so instead of a column of gaps.
 */
export function SessionStatistics({ statistics }: { statistics: AdminSessionStatistics | null }) {
  const rate = statistics?.output_tokens_per_second;
  const rows = [
    {
      label: 'LLM time',
      value: duration(statistics?.model_seconds),
      description: 'Estimated time outside tool intervals, including agent harness overhead.',
    },
    {
      label: 'Tool time',
      value: duration(statistics?.tool_seconds),
      description:
        'Estimated from recorded tool calls and results. Overlapping intervals are counted once.',
    },
    {
      label: 'Avg time to first output',
      value: duration(statistics?.first_output_seconds),
      description:
        'Time from the turn starting to its first recorded output event, including sandbox, workspace and agent startup and the wait for a whole message block; averaged over runs with a recorded sample when the turn restarted. Not time to first token.',
    },
    {
      label: 'Tokens per second (TPS)',
      value:
        typeof rate === 'number' && Number.isFinite(rate) && rate >= 0
          ? `${number(rate)} tok/s`
          : UNAVAILABLE,
      description:
        'Runtime-reported output tokens divided by estimated LLM time, where both were measured.',
    },
  ];

  return (
    <Section id="turn-statistics-heading" title="Turn statistics">
      {measured(statistics) ? (
        <StatStrip label="Turn statistics">
          {rows.map((row) => (
            <Stat
              key={row.label}
              label={<span title={row.description}>{row.label}</span>}
              value={
                row.value === UNAVAILABLE ? (
                  <span className={`text-sm font-normal tracking-normal ${EMPTY_VALUE}`}>
                    {row.value}
                  </span>
                ) : (
                  row.value
                )
              }
            />
          ))}
        </StatStrip>
      ) : (
        <p className={SECTION_TEXT}>
          Unavailable: the turn recorded no agent activity to estimate them from.
        </p>
      )}
    </Section>
  );
}
