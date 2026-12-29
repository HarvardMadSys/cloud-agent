'use client';

// Which window the page is of: one that ends now, or days of its own.

import { Select } from '@/components/ui/Select';
import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import { DayField } from '../DayField';
import { TOOLBAR_SELECT } from '../shared';
import { daysOf, PERIODS, windowTimes } from './present';

const BASIS =
  'Turns created in this window, with the tokens their agents reported. Days are UTC. A running turn may not be fully counted yet.';

/** What the choice of a window holds while it is of days. */
export const DATES = 'dates';

const OPTIONS = [
  ...PERIODS.map(({ key, label }) => ({ value: key, label })),
  { value: DATES, label: 'Dates…' },
];

export function PeriodSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Select
      aria-label="Turn created"
      title={BASIS}
      className={`${TOOLBAR_SELECT} shrink-0`}
      value={value}
      onValueChange={onChange}
      options={OPTIONS}
    />
  );
}

/** The window's days, to choose others. A link's window can start and end within one. */
export function PeriodDays({
  filters,
  onChange,
}: {
  filters: AdminUsageFilters;
  onChange: (one: string, other: string) => void;
}) {
  const [first, last] = daysOf(filters);
  const times = windowTimes(filters);
  // On a phone, two date fields fit side by side only with their labels over them.
  const field = {
    title: 'A UTC day',
    layout: 'inline',
    className: 'max-sm:flex-1 max-sm:flex-col max-sm:items-stretch max-sm:gap-1',
  } as const;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 max-sm:w-full max-sm:gap-x-3">
      <DayField
        {...field}
        label="From"
        value={first}
        onChange={(day) => day && onChange(day, last)}
      />
      <DayField
        {...field}
        label="To"
        value={last}
        onChange={(day) => day && onChange(first, day)}
      />
      {times && <span className="text-xs tabular-nums text-secondary">{times}</span>}
    </div>
  );
}
