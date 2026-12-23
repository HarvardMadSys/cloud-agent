'use client';

import { useT } from '@/components/providers';
import { formatBytes, formatCpu, formatDuration } from '@/lib/metricFormat';
import type { ProcessObservation } from '../types';

function formatIo(
  read: number | null | undefined,
  write: number | null | undefined,
): string | null {
  const shownRead = formatBytes(read);
  const shownWrite = formatBytes(write);
  if (shownRead === null && shownWrite === null) return null;
  return `r${shownRead ?? '—'} w${shownWrite ?? '—'}`;
}

/** The programs an attempt ran, and a notice when the host may have missed some. */
export function ProcessObservationTable({
  processes,
  complete,
}: {
  processes: ProcessObservation[];
  complete: boolean;
}) {
  const t = useT();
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
              {processes.map((process) => (
                <tr
                  key={process.processSeq}
                  className="border-t border-gray-100 dark:border-white/5"
                >
                  <td
                    className="max-w-48 truncate py-1 pr-3 font-mono text-gray-700 dark:text-gray-300"
                    title={process.executable ?? process.comm}
                  >
                    {process.executable ?? process.comm}
                  </td>
                  <td className="py-1 text-right tabular-nums">{process.pid}</td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    +{formatDuration(process.startedOffsetMs)}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatDuration(process.durationMs) ?? t('measurements.stillRunning')}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatCpu(process.cpuUsec) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatBytes(process.memPeakBytes) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {formatIo(process.ioReadBytes, process.ioWriteBytes) ?? '—'}
                  </td>
                  <td className="py-1 pl-3 text-right tabular-nums">{process.exitCode ?? '—'}</td>
                  <td className="py-1 pl-3 text-right tabular-nums">
                    {process.toolCallSeqs.length ? process.toolCallSeqs.join(', ') : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {!complete ? (
        <p className="mt-1 text-[12px] text-amber-700 dark:text-amber-400">
          {t('measurements.processesIncomplete')}
        </p>
      ) : null}
    </div>
  );
}
