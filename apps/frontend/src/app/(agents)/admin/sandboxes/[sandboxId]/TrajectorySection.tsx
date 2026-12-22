import type { AdminSandboxTrajectoryEvent } from '@/lib/api/adminSandboxes';

import { AccountName } from '../../accountNames';
import { Section } from '../../console';
import { BUTTON, Time } from '../../shared';

function eventLabel(value: string): string {
  const label = value.trim().replace(/[._-]+/g, ' ');
  return label ? label[0].toUpperCase() + label.slice(1) : 'Lifecycle event';
}

function stateLabel(value: string): string {
  return value.replaceAll('_', ' ');
}

function detailValue(value: unknown): string {
  if (value === null) return 'null';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/** The sandbox's recorded lifecycle, earliest first, with the way to read more of it. */
export function TrajectorySection({
  events,
  observedAt,
  more,
  loadingMore,
  onLoadMore,
}: {
  events: AdminSandboxTrajectoryEvent[];
  observedAt: string;
  /** Whether the server holds events this page has not read yet. */
  more: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
}) {
  return (
    <Section
      id="sandbox-trajectory-heading"
      title="Trajectory"
      note="Recorded lifecycle, ordered from earliest to latest."
      actions={
        <p className="text-xs text-muted">
          Observed <Time value={observedAt} />
        </p>
      }
    >
      {events.length ? (
        <ol aria-label="Sandbox trajectory" className="-mt-3">
          {events.map((event) => (
            <TrajectoryEvent key={event.id} event={event} />
          ))}
        </ol>
      ) : (
        <p className="text-sm text-secondary">No lifecycle events are recorded for this sandbox.</p>
      )}
      {more && (
        <div className="mt-4">
          <button
            type="button"
            className={BUTTON}
            disabled={loadingMore}
            onClick={() => onLoadMore()}
          >
            {loadingMore ? 'Loading…' : 'Load more events'}
          </button>
        </div>
      )}
    </Section>
  );
}

function TrajectoryEvent({ event }: { event: AdminSandboxTrajectoryEvent }) {
  const details = Object.entries(event.details ?? {});
  return (
    <li className="border-b border-border/60 py-3 text-sm leading-5 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="font-medium text-foreground">{eventLabel(event.event_type)}</h3>
        <Time value={event.created_at} className="text-xs tabular-nums text-muted" />
      </div>
      {(event.from_state || event.to_state) && (
        <p className="mt-0.5 text-foreground">
          {event.from_state ? stateLabel(event.from_state) : 'unknown'}
          {' → '}
          {event.to_state ? stateLabel(event.to_state) : 'unknown'}
        </p>
      )}
      <p className="mt-0.5 text-xs text-secondary">
        Source: {event.source}
        {event.actor_id?.startsWith('admin:') ? (
          <>
            {' · Actor: '}
            <AccountName id={event.actor_id} />
          </>
        ) : (
          event.actor_id && ` · Actor: ${event.actor_id}`
        )}
        {` · Generation ${event.generation}`}
        {' · '}Event #{event.id}
      </p>
      {details.length > 0 && (
        <dl className="mt-2 grid gap-x-6 gap-y-2 border-l border-border pl-3 text-xs leading-5 sm:grid-cols-2">
          {details.map(([label, value]) => (
            <div key={label} className="min-w-0">
              <dt className="text-secondary">{eventLabel(label)}</dt>
              <dd className="whitespace-pre-wrap break-words font-mono text-foreground">
                {detailValue(value)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}
