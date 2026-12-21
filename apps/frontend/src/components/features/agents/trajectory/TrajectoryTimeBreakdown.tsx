import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { AgentJobApi } from '@/lib/api/agents';
import { LiveDot, TIME_SWATCH } from './OverviewStrip';
import { useTimeBreakdown } from './useTimeBreakdown';

export function TrajectoryTimeBreakdown({ jobs }: { jobs: AgentJobApi[] }) {
  const t = useT();
  const { attempts, partial, approximate, incomplete, execution, tools, other, live } =
    useTimeBreakdown(jobs);

  return (
    <section
      aria-label={t('trajectory.time.title')}
      className="border-t border-gray-100 px-4 py-3 dark:border-white/5"
    >
      <h3 className="text-[12px] font-medium text-gray-600 dark:text-gray-300">
        {t('trajectory.time.title')}
      </h3>
      {attempts.length === 0 ? (
        <p className="mt-1 text-[12px] text-muted">{t('trajectory.time.none')}</p>
      ) : (
        <>
          {/* The values are neutral: a lane's colour is a swatch beside its
              label, so a tool time is never read as a warning. */}
          <dl className="mt-2 grid grid-cols-3 gap-3 text-[12px]">
            {[
              {
                label: t('trajectory.time.execution'),
                tip: t('metric.recordedExecution'),
                value: execution,
                swatch: null,
              },
              {
                label: t('trajectory.time.tools'),
                tip: t('metric.usingTools'),
                value: tools,
                swatch: TIME_SWATCH.tools,
              },
              {
                label: t('trajectory.time.other'),
                tip: t('metric.otherWork'),
                value: other,
                swatch: TIME_SWATCH.other,
              },
            ].map(({ label, tip, value, swatch }) => (
              <div key={label} title={tip}>
                <dt className="flex items-center gap-1.5 text-gray-500 dark:text-gray-400">
                  {swatch ? (
                    <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${swatch}`} />
                  ) : null}
                  {label}
                </dt>
                <dd className="mt-0.5 flex items-center gap-1.5 text-[13px] font-medium tabular-nums text-gray-800 dark:text-gray-200">
                  {value}
                  {swatch === null && live ? <LiveDot /> : null}
                </dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-[12px] leading-relaxed text-muted">
            {t('trajectory.time.note')}
            {approximate ? ` ${t('trajectory.time.approximate')}` : ''}
            {partial || incomplete ? ` ${t('trajectory.time.partial')}` : ''}
            {live ? ` ${t('trajectory.time.live')}` : ''}
          </p>
          {attempts.length > 1 ? (
            <details className="mt-2 text-[12px] text-gray-500 dark:text-gray-400">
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
                        {t('trajectory.time.executionColumn')}
                      </th>
                      <th scope="col" className="pb-1 pr-3 text-right font-medium">
                        {t('trajectory.lane.tools')}
                      </th>
                      <th scope="col" className="pb-1 text-right font-medium">
                        {t('trajectory.lane.other')}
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
                          {attempt.approximate ? '≈ ' : ''}
                          {formatDuration(attempt.toolsMs) ?? '—'}
                        </td>
                        <td className="text-right">
                          {attempt.approximate && attempt.otherMs !== null ? '≈ ' : ''}
                          {formatDuration(attempt.otherMs) ?? '—'}
                        </td>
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
