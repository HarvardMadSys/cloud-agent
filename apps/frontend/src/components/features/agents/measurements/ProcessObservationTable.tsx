'use client';

import { useT } from '@/components/providers';
import { Duration } from '@/components/ui/Duration';
import { cpuMs, formatBytes, wholeDuration } from '@/lib/metricFormat';
import type { Span } from '@/lib/api/agents/spans';
import { callPlaces } from '@/lib/trajectory/spans';

function formatIo(read: number | undefined, write: number | undefined): string | null {
  const shownRead = formatBytes(read);
  const shownWrite = formatBytes(write);
  if (shownRead === null && shownWrite === null) return null;
  return `r${shownRead ?? '—'} w${shownWrite ?? '—'}`;
}

/** The programs an attempt ran, and a notice when the host may have missed some. */
export function ProcessObservationTable({
  processes,
  calls,
  attemptStartedAt,
  complete,
}: {
  processes: Span[];
  /** The attempt's calls, which the table names by their places. */
  calls: Span[];
  attemptStartedAt: string | null | undefined;
  complete: boolean;
}) {
  const t = useT();
  const attemptStart = Date.parse(attemptStartedAt ?? '');
  return (
    <div className="mt-3">
      {processes.length > 0 ? (
        <div
          role="region"
          aria-label={t('measurements.processDetails')}
          tabIndex={0}
          className="min-w-0 overflow-x-auto rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
        >
          <table className="w-full text-[12px]">
            <thead>
              <tr className="text-left text-secondary">
                <th className="py-1 font-medium">{t('measurements.col.program')}</th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">PID</th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">
                  {t('measurements.col.started')}
                </th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">
                  {t('measurements.col.lifetime')}
                </th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">CPU</th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">
                  {t('measurements.col.peakMemory')}
                </th>
                <th
                  className="whitespace-nowrap py-1 pl-3 text-right font-medium"
                  title={t('measurements.ioTitle')}
                >
                  I/O
                </th>
                <th className="whitespace-nowrap py-1 pl-3 text-right font-medium">
                  {t('measurements.col.exit')}
                </th>
                <th
                  className="whitespace-nowrap py-1 pl-3 text-right font-medium"
                  title={t('measurements.toolCallsTitle')}
                >
                  {t('measurements.col.toolCalls')}
                </th>
              </tr>
            </thead>
            <tbody>
              {processes.map((process) => {
                const { facts } = process;
                const program = facts.executable ?? process.name;
                const start = wholeDuration(Date.parse(process.started_at ?? '') - attemptStart);
                return (
                  <tr key={process.no} className="border-t border-border/60">
                    <td
                      className="max-w-48 truncate py-1 pr-3 font-mono text-secondary"
                      title={program ?? undefined}
                    >
                      {program}
                    </td>
                    <td className="py-1 text-right tabular-nums">{facts.pid}</td>
                    <td className="whitespace-nowrap py-1 pl-3 text-right tabular-nums">
                      {start === null ? '—' : `+${start}`}
                    </td>
                    <td className="whitespace-nowrap py-1 pl-3 text-right tabular-nums">
                      <Duration
                        whole
                        ms={process.duration_ms}
                        none={t('measurements.stillRunning')}
                      />
                    </td>
                    <td className="whitespace-nowrap py-1 pl-3 text-right tabular-nums">
                      <Duration whole ms={cpuMs(facts.cpu_usec)} none="—" />
                    </td>
                    <td className="py-1 pl-3 text-right tabular-nums">
                      {formatBytes(facts.mem_peak_bytes) ?? '—'}
                    </td>
                    <td className="py-1 pl-3 text-right tabular-nums">
                      {formatIo(facts.io_read_bytes, facts.io_write_bytes) ?? '—'}
                    </td>
                    <td className="py-1 pl-3 text-right tabular-nums">{facts.exit_code ?? '—'}</td>
                    <td className="py-1 pl-3 text-right tabular-nums">
                      {callPlaces(process, calls).join(', ') || '—'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {!complete ? (
        <p className="mt-1 text-[12px] text-status-warning">
          {t('measurements.processesIncomplete')}
        </p>
      ) : null}
    </div>
  );
}
