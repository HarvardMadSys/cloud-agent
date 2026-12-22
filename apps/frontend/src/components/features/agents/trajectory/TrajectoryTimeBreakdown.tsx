import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { AgentJobApi } from '@/lib/api/agents';
import { LiveDot, TIME_SWATCH } from './OverviewStrip';
import { elapsedNote, useTimeBreakdown } from './useTimeBreakdown';

/**
 * The runs' one length, Elapsed, over a bar of its two parts: time using tools
 * and the rest. What a total leaves out, what a — means, and that calls were
 * timed from messages, is said in the number's tooltip.
 */
export function TrajectoryTimeBreakdown({ jobs }: { jobs: AgentJobApi[] }) {
  const t = useT();
  const { attempts, approximate, leftOut, execution, tools, other, shares, live } =
    useTimeBreakdown(jobs);
  const missing = (value: string, partial: boolean) => {
    if (value === '—') return t('trajectory.time.unavailable');
    return partial ? t('trajectory.time.partial') : null;
  };
  const executionNote = elapsedNote(execution, leftOut.execution);
  const tip = (...lines: (string | null)[]) => lines.filter(Boolean).join('\n');
  const approximateNote = approximate ? t('trajectory.time.approximate') : null;
  const parts = [
    {
      label: t('trajectory.time.tools'),
      tip: tip(t('metric.usingTools'), approximateNote, missing(tools, leftOut.tools)),
      value: tools,
      swatch: TIME_SWATCH.tools,
    },
    {
      label: t('trajectory.time.other'),
      tip: tip(t('metric.otherWork'), approximateNote, missing(other, leftOut.other)),
      value: other,
      swatch: TIME_SWATCH.other,
    },
  ];

  return (
    <section aria-label={t('trajectory.time.title')} className="border-t border-border px-4 py-3">
      <h3 className="text-[12px] font-medium text-secondary">{t('trajectory.time.title')}</h3>
      {attempts.length === 0 ? (
        <p className="mt-1 text-[12px] text-secondary">{t('trajectory.time.none')}</p>
      ) : (
        <>
          <dl className="mt-2 text-[12px]">
            <div
              title={tip(
                t('metric.recordedExecution'),
                live ? t('trajectory.time.live') : null,
                executionNote ? t(executionNote) : null,
              )}
              className="flex items-baseline gap-2"
            >
              <dt className="text-secondary">{t('trajectory.time.execution')}</dt>
              <dd className="flex items-center gap-1.5 text-[13px] font-medium tabular-nums text-foreground">
                {execution}
                {live ? <LiveDot /> : null}
              </dd>
            </div>
          </dl>
          {shares ? (
            // The parts as shares of one bar; their numbers are listed under it.
            <div
              aria-hidden="true"
              data-time-bar="true"
              className="mt-2 flex h-1.5 gap-px overflow-hidden rounded-full bg-surface-hover"
            >
              <span className={TIME_SWATCH.tools} style={{ width: `${shares.tools * 100}%` }} />
              <span className={TIME_SWATCH.other} style={{ width: `${shares.other * 100}%` }} />
            </div>
          ) : null}
          {/* The values are neutral: a part's colour is a swatch beside its
              label, so a tool time is never read as a warning. */}
          <dl className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[12px]">
            {parts.map(({ label, tip: partTip, value, swatch }) => (
              <div key={label} title={partTip} className="flex items-center gap-1.5">
                <dt className="flex items-center gap-1.5 text-secondary">
                  <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-[2px] ${swatch}`} />
                  {label}
                </dt>
                <dd className="tabular-nums text-foreground">{value}</dd>
              </div>
            ))}
          </dl>
          {attempts.length > 1 ? (
            <details className="mt-2 text-[12px] text-secondary">
              <summary className="cursor-pointer">
                {t('trajectory.time.byAttempt', { count: attempts.length })}
              </summary>
              <div className="mt-2 max-h-40 overflow-auto">
                <table className="w-full whitespace-nowrap text-left tabular-nums">
                  <thead>
                    <tr>
                      <th scope="col" className="pb-1 font-medium">
                        {t('trajectory.time.turnAttempt')}
                      </th>
                      <th scope="col" className="pb-1 pr-3 text-right font-medium">
                        {t('trajectory.time.execution')}
                      </th>
                      <th scope="col" className="pb-1 pr-3 text-right font-medium">
                        {t('trajectory.time.tools')}
                      </th>
                      <th scope="col" className="pb-1 text-right font-medium">
                        {t('trajectory.time.other')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {attempts.map((attempt) => (
                      <tr key={attempt.key}>
                        <th scope="row" className="py-0.5 font-normal">
                          {attempt.turnNo} / {attempt.attemptNo ?? '—'}
                        </th>
                        <td className="pr-3 text-right">
                          {formatDuration(attempt.durationMs) ?? '—'}
                        </td>
                        <td className="pr-3 text-right">
                          {formatDuration(attempt.toolsMs) ?? '—'}
                        </td>
                        <td className="text-right">{formatDuration(attempt.otherMs) ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
        </>
      )}
    </section>
  );
}
