'use client';

// The small pieces a server row's cells are made of: the status badge, a
// measured reading with its bar, and the toggle that opens the row's details.

import type { AgentRunnerHost } from '@/lib/api/admin';

import type { CapacityCell } from './capacity';
import { hostStatusLabel } from './format';

const STATUS_STYLES: Record<string, string> = {
  online:
    'bg-emerald-50 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 ring-emerald-600/20 dark:ring-emerald-500/25',
  draining:
    'bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-400 ring-amber-600/20 dark:ring-amber-500/25',
  enrolling:
    'bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-400 ring-blue-600/20 dark:ring-blue-500/25',
  disabled:
    'bg-gray-100 dark:bg-white/5 text-gray-600 dark:text-gray-400 ring-gray-500/20 dark:ring-white/15',
};

export function StatusBadge({ host }: { host: AgentRunnerHost }) {
  const style = STATUS_STYLES[host.status] ?? STATUS_STYLES.disabled;
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[12px] font-medium ring-1 ring-inset ${style}`}
    >
      {hostStatusLabel(host)}
    </span>
  );
}

/**
 * A 0-100 reading as a bar under its number.
 *
 * The chart's own axis, at the size of a table cell. A fleet is read down this
 * column, and "8%" and "82%" are the same shape of text; the bar is what makes
 * the difference visible without reading. It is drawn only for a value that was
 * measured — the same rule the number follows — and `aria-hidden`, because the
 * number beside it is the accessible reading and an unlabelled bar is not.
 */
function Meter({ value, muted }: { value: number; muted: boolean }) {
  const width = Math.min(100, Math.max(0, value));
  return (
    <span
      aria-hidden
      className="mt-1.5 block h-1 w-16 overflow-hidden rounded-full bg-gray-200/80 dark:bg-white/10"
    >
      <span
        className={`block h-full rounded-full ${
          muted ? 'bg-gray-400 dark:bg-gray-500' : 'bg-crimson/60 dark:bg-crimson-light/60'
        }`}
        style={{ width: `${width}%` }}
      />
    </span>
  );
}

export function CapabilityCell({
  cell,
  muted = false,
  meter = null,
}: {
  cell: CapacityCell;
  muted?: boolean;
  /** The cell's own 0-100 reading, or null when nothing was measured. */
  meter?: number | null;
}) {
  return (
    <div
      // A stale observation keeps its number and loses its confidence; the
      // muted value reinforces the explicit warning under Status.
      className={muted ? 'text-gray-500 dark:text-gray-400' : 'text-gray-800 dark:text-gray-200'}
      title={cell.title ?? undefined}
    >
      <span className="block whitespace-nowrap tabular-nums">{cell.text}</span>
      {meter !== null && <Meter value={meter} muted={muted} />}
      {cell.note !== null && (
        <span className="mt-0.5 block whitespace-nowrap text-[12px] text-gray-500 dark:text-gray-400">
          {cell.note}
        </span>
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
        className={`h-3 w-3 transition-transform ${open ? 'rotate-90' : ''}`}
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
