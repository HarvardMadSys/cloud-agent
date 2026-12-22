import { EMPTY_VALUE } from '../console';

// What the session page and the turn page share beyond `console.tsx`: the
// text of a section, a caveat, and a fact row whose value explains itself on
// hover.

/** A line of a section that says there is nothing to show, or what a figure covers. */
export const SECTION_TEXT = 'text-sm leading-6 text-secondary';
/** A caveat about the figures beside it. */
export const CAVEAT = 'text-xs leading-5 text-status-warning';

/**
 * One measured value as a fact row, its figure at the far end. `detail` is
 * what the figure covers or why it is missing: on hover, and read after the
 * value by a screen reader.
 */
export function Reading({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string | null;
}) {
  return (
    <div className="flex items-baseline justify-between gap-x-6 border-b border-border/60 py-2.5 text-sm leading-5">
      <dt className="min-w-0 text-secondary">{label}</dt>
      <dd
        className={`shrink-0 text-right tabular-nums ${value === 'Unavailable' ? EMPTY_VALUE : 'text-foreground'}`}
        title={detail ?? undefined}
        aria-label={detail ? `${value}. ${detail}` : undefined}
      >
        {value}
      </dd>
    </div>
  );
}
