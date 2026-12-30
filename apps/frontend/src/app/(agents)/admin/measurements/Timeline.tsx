import { STAGE_FILL } from '@/design/colors/charts';

import {
  ATTACHED_STAGE_NOTE,
  GAP_NOTE,
  TRUNCATED_STAGE_NOTE,
  duration,
  producerLabel,
  type FormattedDuration,
  type TimelineRow,
} from './present';

export const TIMELINE_LABEL = 'Where the time went';

/**
 * Each stage with its place in the total under it, so that both fit a narrow panel. `sums` is for
 * stages that follow one another: each then has its share of the total, which ends the table.
 */
export function Timeline({
  rows,
  totalUs,
  sums = false,
  format = duration,
}: {
  rows: TimelineRow[];
  /** What the whole width stands for. */
  totalUs: number;
  sums?: boolean;
  /** Writes a length out, given in microseconds. */
  format?: (us: number | null) => FormattedDuration;
}) {
  return (
    <table
      className="mt-2 w-full table-fixed text-left align-top text-[13px] leading-5"
      aria-label={TIMELINE_LABEL}
    >
      <colgroup>
        <col />
        <col className="w-24" />
        {sums ? <col className="w-14" /> : null}
      </colgroup>
      <thead className="sr-only">
        <tr>
          <th>Stage</th>
          <th>Duration</th>
          {sums ? <th>Share of the total</th> : null}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <TimelineLine key={row.key} {...{ row, sums, format }} total={totalUs} />
        ))}
        {sums ? <Total of={format(totalUs)} /> : null}
      </tbody>
    </table>
  );
}

function Total({ of: total }: { of: FormattedDuration }) {
  return (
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
  );
}

/** A hatch, so an interval nothing covers reads as empty rather than as work. */
const HATCH = 'repeating-linear-gradient(135deg, currentColor 0 2px, transparent 2px 5px)';

function nameClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'italic text-muted';
  if (row.kind === 'attached') return '';
  return row.whole ? 'font-medium text-foreground' : 'text-foreground';
}

function barClass(row: TimelineRow): string {
  if (row.kind === 'gap') return 'text-muted';
  if (row.problem) return STAGE_FILL.failed;
  if (row.whole) return STAGE_FILL.whole;
  return row.depth ? STAGE_FILL.inside : STAGE_FILL.stage;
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

function TimelineLine({
  row,
  total,
  sums,
  format,
}: {
  row: TimelineRow;
  total: number;
  sums: boolean;
  format: (us: number | null) => FormattedDuration;
}) {
  const measured = format(row.durationUs);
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
        style={row.depth ? { paddingLeft: `${row.depth * 1.25}rem` } : undefined}
        title={nameTitle(row)}
      >
        {row.name}
        {row.source && <span className="text-secondary"> · {producerLabel(row.source)}</span>}
        {row.problem && <span className="ml-1.5 text-status-error">{row.problem}</span>}
        {row.standing && <span className="ml-1.5 font-normal text-secondary">{row.standing}</span>}
        {placed && <Bar row={row} total={total} />}
      </th>
      <td
        className="pl-3 pt-1.5 text-right tabular-nums"
        title={durationTitle(row, measured.exact)}
      >
        {measured.display}
      </td>
      {sums ? (
        <td className="pl-2 pt-1.5 text-right tabular-nums text-muted">{row.share ?? ''}</td>
      ) : null}
    </tr>
  );
}
