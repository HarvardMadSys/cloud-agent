import type { ComponentProps } from 'react';

import type { AdminSandboxHistoryEvent } from '@/lib/api/adminSandboxes';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';

import { AccountName } from '../../accountNames';
import { LoadMore } from '../../CursorList';
import { Time } from '../../shared';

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
export function HistorySection({
  events,
  observedAt,
  list,
}: {
  events: AdminSandboxHistoryEvent[];
  observedAt: string;
  list: ComponentProps<typeof LoadMore>['list'];
}) {
  return (
    <Section
      id="sandbox-history-heading"
      // The heading's former id, for links that were saved with it.
      frameId="sandbox-trajectory-heading"
      title="History"
      actions={
        <p className="text-xs text-muted">
          Observed <Time value={observedAt} />
        </p>
      }
    >
      {events.length ? (
        <ol aria-label="Sandbox history" className="-mt-3">
          {events.map((event) => (
            <HistoryEvent key={event.id} event={event} />
          ))}
        </ol>
      ) : (
        <EmptyState>No lifecycle events are recorded for this sandbox.</EmptyState>
      )}
      <LoadMore list={list} what="events" className="mt-4" />
    </Section>
  );
}

function HistoryEvent({ event }: { event: AdminSandboxHistoryEvent }) {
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
