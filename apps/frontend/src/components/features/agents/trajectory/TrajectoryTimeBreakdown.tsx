import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { AgentJobApi } from '@/lib/api/agents';
import { useConversationAttempts } from '../job-detail/conversationMetrics';
import { attemptTotal, useAttemptTimings } from './attemptTimings';

const NO_JOBS: AgentJobApi[] = [];

export function TrajectoryTimeBreakdown({ jobs }: { jobs: AgentJobApi[] }) {
  const t = useT();
  // On a conversation page the line under the composer has read these turns'
  // timing already; reading it here too would send every request twice.
  const conversation = useConversationAttempts();
  const shared = conversation?.jobs === jobs ? conversation : null;
  const own = useAttemptTimings(shared ? NO_JOBS : jobs);
  const attempts = shared ? shared.attempts : own;
  const partial = shared?.partial ?? false;
  const complete = attempts.filter((attempt) => attempt.otherMs !== null).length;
  const approximate = attempts.some((attempt) => attempt.approximate);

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
          <dl className="mt-2 grid grid-cols-3 gap-3 text-[12px]">
            {[
              {
                label: t('trajectory.time.execution'),
                value: attemptTotal(attempts, 'durationMs', partial),
                tone: '',
              },
              {
                label: t('trajectory.time.tools'),
                value: attemptTotal(attempts, 'toolsMs', partial),
                tone: 'text-amber-600 dark:text-amber-400',
              },
              {
                label: t('trajectory.time.other'),
                value: attemptTotal(attempts, 'otherMs', partial),
                tone: 'text-violet-600 dark:text-violet-400',
              },
            ].map(({ label, value, tone }) => (
              <div key={label}>
                <dt className="text-gray-500 dark:text-gray-400">{label}</dt>
                <dd
                  className={`mt-0.5 text-[13px] font-medium tabular-nums ${tone || 'text-gray-800 dark:text-gray-200'}`}
                >
                  {value}
                </dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-[12px] leading-relaxed text-muted">
            {t('trajectory.time.note')}
            {approximate ? ` ${t('trajectory.time.approximate')}` : ''}
            {partial || complete < attempts.length ? ` ${t('trajectory.time.partial')}` : ''}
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
