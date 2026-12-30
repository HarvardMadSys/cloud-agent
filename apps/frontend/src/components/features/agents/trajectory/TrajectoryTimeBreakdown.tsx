import { Disclosure } from '@/components/ui/Disclosure';
import { Duration } from '@/components/ui/Duration';
import { Fact, Facts } from '@/components/ui/Facts';
import { LiveDot } from '@/components/ui/LiveDot';
import { useT } from '@/components/providers';
import { TIME_SWATCH } from '@/design/colors/trajectory';
import { elapsedNote, useTimeBreakdown } from './useTimeBreakdown';

/**
 * The runs' one length, Elapsed, over a bar of its two parts: time using tools and the rest. What
 * a total leaves out is said in the number's tooltip.
 */
export function TrajectoryTimeBreakdown() {
  const t = useT();
  const { attempts, approximate, leftOut, whole, shares, live } = useTimeBreakdown();
  const { execution, tools, other } = whole;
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
    <section
      aria-label={t('trajectory.time.title')}
      className="border-t border-border px-4 pb-3 pt-2"
    >
      <h3 className="text-[12px] font-medium text-secondary">{t('trajectory.time.title')}</h3>
      {attempts.length === 0 ? (
        <p className="mt-1 text-[12px] text-secondary">{t('trajectory.time.none')}</p>
      ) : (
        <>
          <Facts look="inline" className="mt-2 text-[12px]">
            <Fact
              label={t('trajectory.time.execution')}
              tip={tip(
                t('metric.recordedExecution'),
                live ? t('trajectory.time.live') : null,
                executionNote ? t(executionNote) : null,
              )}
            >
              <span className="flex items-center gap-1.5 text-[13px] font-medium tabular-nums">
                {execution}
                {live ? <LiveDot data-live-dot="" size="sm" /> : null}
              </span>
            </Fact>
          </Facts>
          {shares ? (
            <div
              aria-hidden="true"
              data-time-bar="true"
              className="mt-2 flex h-1.5 gap-px overflow-hidden rounded-full bg-surface-hover"
            >
              <span className={TIME_SWATCH.tools} style={{ width: `${shares.tools * 100}%` }} />
              <span className={TIME_SWATCH.other} style={{ width: `${shares.other * 100}%` }} />
            </div>
          ) : null}
          <Facts look="inline" className="mt-1.5 text-[12px] tabular-nums">
            {parts.map(({ label, tip: partTip, value, swatch }) => (
              <Fact
                key={label}
                tip={partTip}
                label={
                  <>
                    <span
                      aria-hidden="true"
                      className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-[2px] align-middle ${swatch}`}
                    />
                    {label}
                  </>
                }
              >
                {value}
              </Fact>
            ))}
          </Facts>
          {attempts.length > 1 ? (
            <Disclosure
              className="mt-2 text-[12px] text-secondary"
              summary={t('trajectory.time.byAttempt', { count: attempts.length })}
            >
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
                          <Duration ms={attempt.durationMs} none="—" />
                        </td>
                        <td className="pr-3 text-right">
                          <Duration ms={attempt.toolsMs} none="—" />
                        </td>
                        <td className="text-right">
                          <Duration ms={attempt.otherMs} none="—" />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Disclosure>
          ) : null}
        </>
      )}
    </section>
  );
}
