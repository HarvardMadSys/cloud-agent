'use client';

import { useState } from 'react';

import { FormField, type FieldLayout } from '@/components/ui/FormField';

/** A day before it is one whose year is still being typed. */
const FIRST_DAY = '2000-01-01';

/** A day of a range, as `2026-11-03`, or nothing. It answers once a whole day is typed. */
export function DayField({
  label,
  title,
  value,
  layout,
  className,
  onChange,
}: {
  label: string;
  /** Whose day it is. */
  title: string;
  value: string;
  layout?: FieldLayout;
  className?: string;
  onChange: (value: string) => void;
}) {
  const [typed, setTyped] = useState(value);
  const [last, setLast] = useState(value);
  if (last !== value) {
    setLast(value);
    setTyped(value);
  }
  return (
    <FormField label={label} layout={layout} className={className}>
      {/* No min or max: a range given backwards is read forwards. */}
      <input
        type="date"
        title={title}
        value={typed}
        onChange={({ target }) => {
          setTyped(target.value);
          // While a year is typed the field holds 0002, 0020 and 0202, and no day at all while a
          // part of it is empty.
          if (target.value ? target.value >= FIRST_DAY : !target.validity.badInput)
            onChange(target.value);
        }}
        onBlur={({ target }) => {
          if (target.value < FIRST_DAY) setTyped(value);
        }}
        className="ui-input w-full"
      />
    </FormField>
  );
}
