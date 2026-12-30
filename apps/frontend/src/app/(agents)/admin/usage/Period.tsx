'use client';

// Which window the page is of: one that ends now, or days of its own.

import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';

import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import { TOOLBAR_SELECT } from '../shared';
import { dayRange } from './dashboard';
import { daysOf, daysProblem, PERIODS, windowTimes } from './present';

const BASIS =
  'Turns created in this window, with the tokens their agents reported. Days are UTC. A running turn may not be fully counted yet.';

/** What the choice of a window holds while it is of days. */
export const DATES = 'dates';

const OPTIONS = [
  ...PERIODS.map(({ key, label }) => ({ value: key, label })),
  { value: DATES, label: 'Dates…' },
];

/** The name of the field that chooses the period. */
export const PERIOD = 'Turn created';

export function PeriodSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Select
      aria-label={PERIOD}
      title={BASIS}
      className={`${TOOLBAR_SELECT} shrink-0`}
      value={value}
      onValueChange={onChange}
      options={OPTIONS}
    />
  );
}

/** A date field answers each key: 12, typed as a month, is 1 first. */
const TYPING_MS = 600;

type Days = [first: string, last: string];

/**
 * The days in the fields: the window's, or what is being typed over them. They become the window
 * once they are complete and make one; until then the figures and the fields differ, and `problem`
 * says why. A key waits for the next, also in the calendar; a click on a day, Enter or leaving the
 * field does not.
 */
function useTypedDays(filters: AdminUsageFilters, onChange: (days: Days) => void) {
  const shown = daysOf(filters);
  const key = `${filters.since} ${filters.until}`;
  const [draft, setDraft] = useState({ key, days: shown, problem: null as string | null });
  if (draft.key !== key) setDraft({ key, days: shown, problem: null });
  const keyed = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  // Another window, as Back leads to, takes the place of what was typed.
  useEffect(() => () => clearTimeout(timer.current), [key]);

  function settle(days: Days) {
    clearTimeout(timer.current);
    const changed = days.join() !== shown.join();
    const problem = changed ? daysProblem(...days) : null;
    setDraft((last) => ({ ...last, problem }));
    if (changed && problem === null) onChange(days);
  }
  function hold(days: Days) {
    clearTimeout(timer.current);
    setDraft((last) => ({ ...last, days }));
    timer.current = setTimeout(() => settle(days), TYPING_MS);
  }

  // The browser's own `change`, which React does not pass on: it follows each key typed into the
  // field, but of the calendar's days only the one it closes over.
  const fields = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = fields.current;
    const chosen = () => {
      if (!keyed.current) settle(draft.days);
    };
    element?.addEventListener('change', chosen);
    return () => element?.removeEventListener('change', chosen);
  });

  const events = {
    onPointerDown: () => {
      keyed.current = false;
    },
    onKeyDown: (event: KeyboardEvent) => {
      keyed.current = true;
      if (event.key === 'Enter') settle(draft.days);
    },
    onBlur: () => settle(draft.days),
  };
  return { shown, days: draft.days, problem: draft.problem, hold, fields, events };
}

/** The window's days, to choose others. A link's window can start and end within one. */
export function PeriodDays({
  filters,
  onChange,
}: {
  filters: AdminUsageFilters;
  onChange: (first: string, last: string) => void;
}) {
  const { shown, days, problem, hold, fields, events } = useTypedDays(filters, (next) =>
    onChange(...next),
  );
  const times = windowTimes(filters);
  const problemId = useId();
  const [first, last] = days;
  const day = (label: string, value: string, change: (value: string) => Days) => (
    // On a phone each has a line of its own, their fields under one another.
    <FormField layout="inline" label={label} className="max-sm:w-full max-sm:[&>label]:w-8">
      {/* No min or max: they would cut short what is typed. */}
      <input
        type="date"
        title="A UTC day"
        value={value}
        onChange={({ target }) => hold(change(target.value))}
        {...events}
        aria-invalid={problem !== null || undefined}
        aria-describedby={problem === null ? undefined : problemId}
        className="ui-input w-full"
      />
    </FormField>
  );
  return (
    <div ref={fields} className="flex flex-wrap items-center gap-x-4 gap-y-2 max-sm:w-full">
      {day('From', first, (value) => [value, last])}
      {day('To', last, (value) => [first, value])}
      {problem !== null ? (
        <ErrorText id={problemId} role="status" className="text-xs">
          {problem} Showing {dayRange(...shown)}.
        </ErrorText>
      ) : (
        times && <span className="text-xs tabular-nums text-secondary">{times}</span>
      )}
    </div>
  );
}
