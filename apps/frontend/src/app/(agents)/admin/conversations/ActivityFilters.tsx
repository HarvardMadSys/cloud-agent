'use client';

import { Select } from '@/components/ui/Select';
import type { AgentJobApiState } from '@/lib/api/agents';
import type { AdminRunFilters } from '@/lib/api/adminRuns';

import { windowFilters, windowOfLength, type ActivitySelection } from './filters';
import { UserFilter } from './UserFilter';
import { FILTER_ROW } from '../console';
import { shortDay } from '../usage/dashboard';
import { presetKey } from '../usage/present';
import { dateTime, ICON_BUTTON, TOOLBAR_SELECT } from '../shared';

type SelectionChange = (current: ActivitySelection) => ActivitySelection;

const STATES: AgentJobApiState[] = ['queued', 'running', 'succeeded', 'failed', 'cancelled'];

/**
 * The result filter in the words of the level it narrows. A session is listed
 * when one of its turns has the result, whatever the session's own state, so
 * the session level says "Has a turn that…" rather than naming a session state.
 */
const SESSION_RESULTS: Record<AgentJobApiState, string> = {
  queued: 'Has a turn that is queued',
  running: 'Has a turn that is running',
  succeeded: 'Has a turn that succeeded',
  failed: 'Has a turn that failed',
  cancelled: 'Has a turn that was cancelled',
};

function resultOptions(
  level: ActivitySelection['level'],
): { value: AgentJobApiState | ''; label: string }[] {
  if (level === 'sessions') {
    return [
      { value: '', label: 'All sessions' },
      ...STATES.map((value) => ({ value, label: SESSION_RESULTS[value] })),
    ];
  }
  return [{ value: '', label: 'All results' }, ...STATES.map((value) => ({ value, label: value }))];
}

const DEFAULT_WINDOW_MS = 7 * 86_400_000;

/** How long the applied window is, read from the window itself. */
function windowLength(filters: AdminRunFilters): number {
  const span = Date.parse(filters.until ?? '') - Date.parse(filters.since ?? '');
  return Number.isFinite(span) && span > 0 ? span : DEFAULT_WINDOW_MS;
}

/** The exact ends of a linked window, local and then UTC, for its label's hover. */
function windowTitle({ since, until }: AdminRunFilters): string {
  const ends = (utc: boolean) => `${dateTime(since, { utc })} – ${dateTime(until, { utc })}`;
  return `${ends(false)}\n${ends(true)}`;
}

/**
 * Which turns the sessions and turns levels show: whose they are, when they
 * were created and how they ended. Every control keeps the others, the exact
 * window included.
 */
export function ActivityFilters({
  view,
  select,
  loading,
  note,
}: {
  /**
   * The identities a usage link arrived with that no control here shows
   * (repository, agent, model, host), stated after the controls.
   */
  note?: string;
  view: ActivitySelection;
  select: (change: SelectionChange) => void;
  loading: boolean;
}) {
  const { filters } = view;
  // The window the admin is actually looking at, so the control names it
  // instead of claiming the last preset that was clicked. A one-day link is
  // Custom, and changing Status must not re-anchor it to seven days.
  const windowDays = presetKey(filters);
  return (
    <div role="group" aria-label="Filters" className={FILTER_ROW}>
      <UserFilter
        userId={filters.user_id}
        onChange={(userId) =>
          select((current) => ({ ...current, filters: { ...current.filters, user_id: userId } }))
        }
      />
      {windowDays === 'custom' && (
        <span className="text-xs text-muted" title={windowTitle(filters)}>
          {shortDay(filters.since)} – {shortDay(filters.until)} UTC
        </span>
      )}
      <Select
        aria-label="Turn created"
        className={`${TOOLBAR_SELECT} shrink-0`}
        value={windowDays}
        onValueChange={(next) => {
          // Choosing a preset is the only action that re-anchors the
          // window, and it keeps every other filter, including the
          // identity a usage link arrived with.
          const days = Number(next);
          select((current) => ({
            ...current,
            days,
            filters: windowFilters(days, current.filters),
          }));
        }}
        options={[
          { value: '7', label: 'Last 7 days' },
          { value: '30', label: 'Last 30 days' },
          { value: '90', label: 'Last 90 days' },
          ...(windowDays === 'custom' ? [{ value: 'custom', label: 'Custom' }] : []),
        ]}
      />
      <Select
        aria-label="Turn result"
        className={`${TOOLBAR_SELECT} shrink-0`}
        value={filters.state ?? ''}
        onValueChange={(next) =>
          // Status is not part of the window. Changing it keeps the exact
          // since/until on screen: re-deriving them from a preset here
          // widened a one-day link back to seven days.
          select((current) => ({
            ...current,
            filters: { ...current.filters, state: next || undefined },
          }))
        }
        options={resultOptions(view.level)}
      />
      {note && (
        <span className="min-w-0 truncate text-xs text-secondary" title={note}>
          {note}
        </span>
      )}
      <button
        className={`${ICON_BUTTON} ml-auto`}
        type="button"
        aria-label="Refresh"
        title="Refresh"
        disabled={loading}
        onClick={() =>
          select((current) => ({
            ...current,
            // A linked window is absolute and stays as linked. Any other
            // window keeps its own length and re-anchors at now, which is
            // what refreshing a list is for.
            filters:
              current.days === null
                ? { ...current.filters }
                : windowOfLength(windowLength(current.filters), current.filters),
          }))
        }
      >
        <svg
          aria-hidden
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
          className="h-4 w-4"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M16.3 10a6.3 6.3 0 1 1-1.85-4.45M16.3 3.8v3.4h-3.4"
          />
        </svg>
      </button>
    </div>
  );
}
