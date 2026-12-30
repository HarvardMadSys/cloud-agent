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

/** Each stage with its place in the total under it, so that both fit a narrow panel. */
export function Timeline({ record }: { record: MeasurementRecord }) {
  const rows = timelineRows(record);
  const total = duration(record.duration_us);
  if (rows.length === 0) {
    return (
      <p className="mt-2 text-[13px] text-secondary">
        Total {total.display}. This record has no stages, so there is no breakdown.
      </p>
    );
  }
  return (
    <table
      className="mt-2 w-full table-fixed text-left align-top text-[13px] leading-5"
      aria-label="Where the time went"
    >
      <colgroup>
        <col />
        <col className="w-24" />
        <col className="w-14" />
      </colgroup>
      <thead className="sr-only">
        <tr>
          <th>Stage</th>
          <th>Duration</th>
          <th>Share of the total</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <TimelineLine key={row.key} row={row} total={record.duration_us} />
        ))}
        <tr className="border-t border-border">
          <th scope="row" className="pt-1.5 font-medium text-foreground">
            Total
          </th>
          <td
            className="pt-1.5 text-right font-medium tabular-nums text-foreground"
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

/** A hatch, so an interval nothing covers reads as empty rather than as work. */
const HATCH = 'repeating-linear-gradient(135deg, currentColor 0 2px, transparent 2px 5px)';

function nameClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'italic text-muted';
  if (row.kind === 'attached') return '';
  return 'text-foreground';
}

function barClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'text-muted';
  if (row.problem) return 'bg-status-error-mark';
  return row.depth ? 'bg-ramp-3' : 'bg-status-info-mark';
}

function nameTitle(row: TimelineRow): string | undefined {
  if (row.kind === 'gap') return GAP_NOTE;
  if (row.kind !== 'attached') return row.rawName ?? undefined;
  const source = row.source ? ` · measured by ${producerLabel(row.source)}` : '';
  return `${row.rawName ?? row.name}${source}. ${ATTACHED_STAGE_NOTE}`;
}

/** Where the row is in the total, across the whole row whatever its depth: one scale for all. */
function Bar({ row, total }: { row: TimelineRow; total: number }) {
  const left = Math.min(100, Math.max(0, ((row.startUs ?? 0) / total) * 100));
  const width = Math.min(100 - left, Math.max(0.4, ((row.durationUs ?? 0) / total) * 100));
  return (
    <div
      aria-hidden="true"
      className="absolute inset-x-0 bottom-1.5 h-1.5 overflow-hidden rounded-sm bg-surface-hover"
    >
      <div
        className={`absolute inset-y-0 rounded-sm ${barClass(row)}`}
        style={{
          left: `${left}%`,
          width: `${width}%`,
          backgroundImage: row.kind === 'gap' ? HATCH : undefined,
        }}
      />
    </div>
  );
}

function durationTitle(row: TimelineRow, exact: string | null): string | undefined {
  if (row.truncated) return `${exact ?? ''} · ${TRUNCATED_STAGE_NOTE}`;
  return exact ?? undefined;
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
  return (
    <tr className={`relative align-top ${attached ? 'text-secondary' : ''}`}>
      <th
        scope="row"
        className={`pt-1.5 font-normal [overflow-wrap:anywhere] ${placed ? 'pb-4' : 'pb-1.5'} ${nameClass(row)}`}
        style={row.depth ? { paddingLeft: '1.25rem' } : undefined}
        title={nameTitle(row)}
      >
        {row.name}
        {attached && row.source && (
          <span className="text-secondary"> · {producerLabel(row.source)}</span>
        )}
        {row.problem && <span className="ml-1.5 text-status-error">{row.problem}</span>}
        {placed && <Bar row={row} total={total} />}
      </th>
      <td
        className="pl-3 pt-1.5 text-right tabular-nums"
        title={durationTitle(row, measured.exact)}
      >
        {measured.display}
      </td>
      <td className="pl-2 pt-1.5 text-right tabular-nums text-muted">{row.share ?? ''}</td>
    </tr>
  );
}
