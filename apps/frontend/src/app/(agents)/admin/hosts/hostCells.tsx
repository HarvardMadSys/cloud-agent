'use client';

// The small pieces a host's fact rows are made of: the status in words, a
// measured reading with its bar, and the toggle that opens the host's details.

import type { AgentRunnerHost } from '@/lib/api/admin';

import { Status, type StatusTone } from '../console';
import type { CapacityCell } from './capacity';
import { hostStatusLabel } from './format';

const STATUS_TONES: Record<string, StatusTone> = {
  online: 'good',
  draining: 'warning',
  enrolling: 'active',
  disabled: 'off',
};

/** The host's status in words, with a dot that repeats it in colour. */
export function StatusBadge({ host }: { host: AgentRunnerHost }) {
  return <Status tone={STATUS_TONES[host.status] ?? 'off'}>{hostStatusLabel(host)}</Status>;
}

/**
 * A 0-100 reading as a bar beside its number.
 *
 * The chart's own axis, at the size of a line of text. "8%" and "82%" are the
 * same shape of text; the bar is what makes the difference visible without
 * reading. It is drawn only for a value that was
 * measured — the same rule the number follows — and `aria-hidden`, because the
 * number beside it is the accessible reading and an unlabelled bar is not.
 */
function Meter({ value, muted }: { value: number; muted: boolean }) {
  const width = Math.min(100, Math.max(0, value));
  return (
    <span aria-hidden className="block h-1 w-16 shrink-0 overflow-hidden rounded-full bg-border">
      <span
        className={`block h-full rounded-full ${muted ? 'bg-border-strong' : 'bg-muted'}`}
        style={{ width: `${width}%` }}
      />
    </span>
  );
}

export function CapabilityCell({
  cell,
  muted = false,
  meter = null,
  className = '',
}: {
  cell: CapacityCell;
  className?: string;
  muted?: boolean;
  /** The cell's own 0-100 reading, or null when nothing was measured. */
  meter?: number | null;
}) {
  return (
    <div
      // A stale observation keeps its number and loses its confidence; the
      // muted value reinforces the explicit warning under Status.
      className={`${muted ? 'text-muted' : 'text-foreground'} ${className}`}
      title={cell.title ?? undefined}
    >
      <span className="flex flex-wrap items-center gap-x-3">
        <span className="tabular-nums">{cell.text}</span>
        {meter !== null && <Meter value={meter} muted={muted} />}
      </span>
      {cell.note !== null && (
        <span className="mt-0.5 block text-xs text-secondary">{cell.note}</span>
      )}
    </div>
  );
}

export function RowToggle({
  open,
  name,
  panelId,
  onClick,
}: {
  open: boolean;
  name: string;
  panelId: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-label={`${open ? 'Hide details for' : 'Show details for'} ${name}`}
      aria-controls={panelId}
      onClick={onClick}
      className="ui-button ui-button-secondary min-h-9 gap-1.5 px-3 py-1.5 text-xs [@media(pointer:coarse)]:min-h-11"
    >
      <svg
        viewBox="0 0 12 12"
        aria-hidden
        className={`h-3 w-3 transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-90' : ''}`}
      >
        <path
          d="M4 2l4 4-4 4"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      {/* The band holds the server's usage history and its runtime settings,
          so the toggle names neither one. */}
      <span aria-hidden="true">Details</span>
    </button>
  );
}
