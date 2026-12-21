// Where one sample's time went: a row per stage with its bar, duration and share of the total.

import type { MeasurementRecord } from '@/lib/api/adminMeasurements';

import {
  ATTACHED_STAGE_NOTE,
  GAP_NOTE,
  TRUNCATED_STAGE_NOTE,
  duration,
  producerLabel,
  timelineRows,
  type TimelineRow,
} from './present';

export function Timeline({ record }: { record: MeasurementRecord }) {
  const rows = timelineRows(record);
  const total = duration(record.duration_us);
  if (rows.length === 0) {
    return (
      <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
        Total {total.display}. This record has no stages, so there is no breakdown.
      </p>
    );
  }
  return (
    <table className="mt-2 w-full table-fixed text-left text-xs" aria-label="Where the time went">
      <colgroup>
        <col className="w-60" />
        <col />
        <col className="w-24" />
        <col className="w-16" />
      </colgroup>
      <thead className="sr-only">
        <tr>
          <th>Stage</th>
          <th>Position in the total</th>
          <th>Duration</th>
          <th>Share of the total</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <TimelineLine key={row.key} row={row} total={record.duration_us} />
        ))}
        <tr className="border-t border-gray-200 dark:border-white/10">
          <th scope="row" className="pt-1.5 font-medium text-gray-700 dark:text-gray-300">
            Total
          </th>
          <td />
          <td
            className="pt-1.5 text-right font-medium tabular-nums text-gray-900 dark:text-gray-100"
            title={total.exact ?? undefined}
          >
            {total.display}
          </td>
          <td />
        </tr>
      </tbody>
    </table>
  );
}

/** A hatch in the text colour, so an interval nothing covers reads as empty rather than as work. */
const HATCH = 'repeating-linear-gradient(135deg, currentColor 0 2px, transparent 2px 5px)';

function nameClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'italic text-gray-500 dark:text-gray-400';
  if (row.kind === 'attached') return '';
  return 'text-gray-800 dark:text-gray-200';
}

function barClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'text-muted';
  if (row.problem) return 'bg-red-500 dark:bg-red-400';
  return row.depth ? 'bg-sky-300 dark:bg-sky-600' : 'bg-sky-500 dark:bg-sky-400';
}

function nameTitle(row: TimelineRow): string | undefined {
  if (row.kind === 'gap') return GAP_NOTE;
  if (row.kind !== 'attached') return row.rawName ?? undefined;
  const source = row.source ? ` · measured by ${producerLabel(row.source)}` : '';
  return `${row.rawName ?? row.name}${source}. ${ATTACHED_STAGE_NOTE}`;
}

function TimelineLine({ row, total }: { row: TimelineRow; total: number }) {
  const measured = duration(row.durationUs);
  const attached = row.kind === 'attached';
  const placed =
    !attached &&
    row.startUs !== null &&
    row.durationUs !== null &&
    Number.isFinite(total) &&
    total > 0;
  const left = placed ? Math.min(100, Math.max(0, ((row.startUs ?? 0) / total) * 100)) : 0;
  const width = placed
    ? Math.min(100 - left, Math.max(0.4, ((row.durationUs ?? 0) / total) * 100))
    : 0;

  return (
    <tr className={attached ? 'text-gray-500 dark:text-gray-400' : ''}>
      <th
        scope="row"
        className={`truncate py-1 pr-3 font-normal ${nameClass(row)}`}
        style={row.depth ? { paddingLeft: '1.25rem' } : undefined}
        title={nameTitle(row)}
      >
        {row.name}
        {attached && row.source && (
          <span className="text-muted"> · {producerLabel(row.source)}</span>
        )}
        {row.problem && (
          <span className="ml-1.5 text-red-600 dark:text-red-400">{row.problem}</span>
        )}
      </th>
      <td className="py-1" aria-hidden>
        {placed && (
          <div className="relative h-2 rounded-sm bg-gray-100 dark:bg-white/5">
            <div
              className={`absolute inset-y-0 rounded-sm ${barClass(row)}`}
              style={{
                left: `${left}%`,
                width: `${width}%`,
                backgroundImage: row.kind === 'gap' ? HATCH : undefined,
              }}
            />
          </div>
        )}
      </td>
      <td
        className="py-1 pl-3 text-right tabular-nums"
        title={
          row.truncated
            ? `${measured.exact ?? ''} · ${TRUNCATED_STAGE_NOTE}`
            : (measured.exact ?? undefined)
        }
      >
        {row.truncated ? '≥ ' : ''}
        {measured.display}
      </td>
      <td className="py-1 pl-2 text-right tabular-nums text-muted">{row.share ?? ''}</td>
    </tr>
  );
}
