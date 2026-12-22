// The kind of change and Include automation apply at once; the form's fields wait for Apply or
// Enter, so typing does not read the log at every keystroke. Whatever applies takes the form's
// fields with it.

import { useEffect, useId, useState } from 'react';

import { Select } from '@/components/ui/Select';

import { FILTER_ROW, QUICK_VIEW } from '../console';
import { BUTTON, INPUT, TOOLBAR_SELECT } from '../shared';
import {
  actionInCategory,
  actionOptions,
  CATEGORY_FILTERS,
  clearForm,
  type AuditFilters,
} from './filters';

type Draft = Pick<AuditFilters, 'q' | 'actor' | 'target' | 'action' | 'from' | 'to'>;

function draftOf(filters: AuditFilters): Draft {
  const { q, actor, target, action, from, to } = filters;
  return { q, actor, target, action, from, to };
}

const CHIP = `ui-focus-ring ${QUICK_VIEW} [@media(pointer:coarse)]:min-h-11`;
const FIELD = 'flex min-w-0 flex-[1_1_9rem] sm:max-w-[11rem] sm:basis-40';
const DAY = 'flex min-w-0 items-center gap-2 text-xs text-secondary';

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
  useEffect(() => setDraft(JSON.parse(applied) as Draft), [applied]);

  const apply = (change: Partial<AuditFilters> = {}) => {
    const next = { ...filters, ...draft, ...change };
    onChange({ ...next, q: next.q.trim(), actor: next.actor.trim(), target: next.target.trim() });
  };
  const edit = (change: Partial<Draft>) => setDraft((current) => ({ ...current, ...change }));
  const cleared = clearForm(filters);

  return (
    <div className="flex flex-col gap-4">
      <div
        role="group"
        aria-label="Show"
        className="flex flex-wrap gap-0.5 border-b border-border pb-3"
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
            className={CHIP}
          >
            {item.label}
          </button>
        ))}
      </div>

      <form
        role="search"
        aria-label="Filter the audit log"
        onSubmit={(event) => {
          event.preventDefault();
          apply();
        }}
        className={FILTER_ROW}
      >
        <label className="flex min-w-0 flex-[1_1_21rem] sm:max-w-sm">
          <span className="sr-only">Search</span>
          <input
            type="search"
            value={draft.q}
            maxLength={200}
            placeholder="Search names, ids, actions, reasons, details"
            onChange={(event) => edit({ q: event.target.value })}
            className={`${INPUT} text-ellipsis`}
          />
        </label>
        <div className="flex min-w-0 flex-[1_1_11rem] sm:max-w-[14rem]">
          <span id={actionLabel} className="sr-only">
            Action
          </span>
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
        <label className={FIELD}>
          <span className="sr-only">By</span>
          <input
            type="text"
            value={draft.actor}
            maxLength={200}
            placeholder="By: name or id"
            onChange={(event) => edit({ actor: event.target.value })}
            className={INPUT}
          />
        </label>
        <label className={FIELD}>
          <span className="sr-only">Acted on</span>
          <input
            type="text"
            value={draft.target}
            maxLength={200}
            placeholder="Acted on: name or id"
            onChange={(event) => edit({ target: event.target.value })}
            className={INPUT}
          />
        </label>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {/* No min or max: auditQuery reads a backwards range forwards, and either bound would
              make the browser refuse the whole form for it. */}
          <label className={DAY}>
            From
            <input
              type="date"
              title="A day in your time zone"
              value={draft.from}
              onChange={(event) => edit({ from: event.target.value })}
              className={INPUT}
            />
          </label>
          <label className={DAY}>
            To
            <input
              type="date"
              title="A day in your time zone"
              value={draft.to}
              onChange={(event) => edit({ to: event.target.value })}
              className={INPUT}
            />
          </label>
        </div>
        <button type="submit" className={BUTTON}>
          Apply filters
        </button>
        {cleared !== null && (
          <button type="button" className={BUTTON} onClick={() => onChange(cleared)}>
            Clear filters
          </button>
        )}
        <label className="flex min-h-8 items-center gap-2 text-sm text-secondary sm:ml-auto [@media(pointer:coarse)]:min-h-11">
          <input
            type="checkbox"
            checked={filters.everyone}
            onChange={(event) => apply({ everyone: event.target.checked })}
            className="h-4 w-4"
          />
          Include automation, the system and accounts changing themselves
        </label>
      </form>
    </div>
  );
}
