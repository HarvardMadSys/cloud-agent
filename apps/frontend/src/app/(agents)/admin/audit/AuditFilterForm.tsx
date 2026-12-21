// The Audit log's filters. The kind of change and Include automation apply at
// once; the fields of the form apply together with Apply or Enter, so typing
// or picking a date does not read the log again at every keystroke. Whatever
// applies takes the form's fields with it, so nothing typed is lost.

import { useEffect, useId, useState, type FormEvent } from 'react';

import { Select } from '@/components/ui/Select';

import { BUTTON, INPUT, TOOLBAR_SELECT } from '../shared';
import {
  actionInCategory,
  actionOptions,
  CATEGORY_FILTERS,
  isFiltered,
  NO_FILTERS,
  type AuditFilters,
} from './filters';

/** The fields that wait for Apply. */
type Draft = Pick<AuditFilters, 'q' | 'actor' | 'target' | 'action' | 'from' | 'to'>;

function draftOf(filters: AuditFilters): Draft {
  const { q, actor, target, action, from, to } = filters;
  return { q, actor, target, action, from, to };
}

const LABEL = 'flex min-w-0 flex-col gap-1 text-xs font-medium text-muted';

export function AuditFilterForm({
  filters,
  onChange,
}: {
  filters: AuditFilters;
  onChange: (next: AuditFilters) => void;
}) {
  const actionLabel = useId();
  const [draft, setDraft] = useState<Draft>(() => draftOf(filters));
  const applied = JSON.stringify(draftOf(filters));
  // A link, Back or Clear changes the filters under the form: show them.
  useEffect(() => setDraft(JSON.parse(applied) as Draft), [applied]);

  const apply = (change: Partial<AuditFilters> = {}) => {
    const next = { ...filters, ...draft, ...change };
    onChange({ ...next, q: next.q.trim(), actor: next.actor.trim(), target: next.target.trim() });
  };
  const edit = (change: Partial<Draft>) => setDraft((current) => ({ ...current, ...change }));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    apply();
  };

  return (
    <div className="flex flex-col gap-4">
      <div
        role="group"
        aria-label="Show"
        className="inline-flex flex-wrap gap-1 self-start rounded-xl border border-border bg-surface-muted p-1"
      >
        {CATEGORY_FILTERS.map((item) => (
          <button
            key={item.label}
            type="button"
            aria-pressed={item.key === filters.category}
            onClick={() =>
              apply({
                category: item.key,
                action: actionInCategory(draft.action, item.key) ? draft.action : '',
              })
            }
            className={`ui-focus-ring min-h-11 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              item.key === filters.category
                ? 'bg-surface text-foreground shadow-subtle'
                : 'text-muted hover:bg-surface-hover hover:text-foreground'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      <form
        role="search"
        aria-label="Filter the audit log"
        onSubmit={submit}
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4"
      >
        <label className={`${LABEL} sm:col-span-2`}>
          Search
          <input
            type="search"
            value={draft.q}
            maxLength={200}
            placeholder="Names, ids, actions, reasons, details"
            onChange={(event) => edit({ q: event.target.value })}
            className={INPUT}
          />
        </label>
        <div className={`${LABEL} sm:col-span-2`}>
          <span id={actionLabel}>Action</span>
          <Select
            aria-labelledby={actionLabel}
            value={draft.action}
            onValueChange={(action) => edit({ action })}
            options={[{ value: '', label: 'All actions' }, ...actionOptions(filters.category)]}
            placeholder={draft.action}
            searchable
            className={`${TOOLBAR_SELECT} w-full`}
          />
        </div>
        <label className={LABEL}>
          By
          <input
            type="text"
            value={draft.actor}
            maxLength={200}
            placeholder="Name or id"
            onChange={(event) => edit({ actor: event.target.value })}
            className={INPUT}
          />
        </label>
        <label className={LABEL}>
          Acted on
          <input
            type="text"
            value={draft.target}
            maxLength={200}
            placeholder="Name or id"
            onChange={(event) => edit({ target: event.target.value })}
            className={INPUT}
          />
        </label>
        {/* No min or max on the days: auditQuery reads a backwards range
            forwards, and either bound would make the browser refuse the whole
            form for it. */}
        <label className={LABEL}>
          From
          <input
            type="date"
            title="A day in your time zone"
            value={draft.from}
            onChange={(event) => edit({ from: event.target.value })}
            className={INPUT}
          />
        </label>
        <label className={LABEL}>
          To
          <input
            type="date"
            title="A day in your time zone"
            value={draft.to}
            onChange={(event) => edit({ to: event.target.value })}
            className={INPUT}
          />
        </label>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 sm:col-span-2 lg:col-span-4">
          <button type="submit" className={BUTTON}>
            Apply filters
          </button>
          {isFiltered(filters) && (
            <button
              type="button"
              className={BUTTON}
              onClick={() => onChange({ ...NO_FILTERS, everyone: filters.everyone })}
            >
              Clear filters
            </button>
          )}
          {/* Not a field of the form: it applies at once, as the kinds above do. */}
          <label className="flex min-h-11 items-center gap-2 text-sm text-muted sm:ml-auto">
            <input
              type="checkbox"
              checked={filters.everyone}
              onChange={(event) => apply({ everyone: event.target.checked })}
              className="h-4 w-4"
            />
            Include automation, the system and accounts changing themselves
          </label>
        </div>
      </form>
    </div>
  );
}
