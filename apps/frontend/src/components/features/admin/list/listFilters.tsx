'use client';

import { useEffect, useRef, type ReactNode } from 'react';
import { FormField } from '@/components/ui/FormField';
import { SearchField } from '@/components/ui/SearchField';
import { Select } from '@/components/ui/Select';
import type { SelectItem } from '@/components/ui/selectModel';
import { useSearchText } from '@/lib/useSearchText';

/**
 * One way to narrow a list or to put it in order. All of them stand in the panel behind Filter,
 * apply at once, and are named under the bar while they are not at their default.
 * `choiceFilter` and `textFilter` make the usual ones.
 */
export interface ListFilter {
  key: string;
  label: string;
  /** What it holds the list to, in words. Null while it is at its default. */
  applied: ReactNode;
  /** What to call it is still read, so `applied` is not shown yet. */
  pending?: boolean;
  /** Puts it back at its default. */
  clear: () => void;
  /** Its field in the panel, with its label. One that only a link sets has none. */
  field?: ReactNode;
  /** It puts the rows in order and leaves none out. */
  sorts?: boolean;
}

/** One of a fixed set. */
export function choiceFilter<T extends string>({
  key,
  label,
  about,
  value,
  initial,
  options,
  applied,
  searchable,
  sorts,
  onChange,
}: {
  key: string;
  label: string;
  /** What the (i) beside the label says. */
  about?: ReactNode;
  value: T;
  /** Its default, which is one of the options. */
  initial: T;
  options: readonly SelectItem<T>[];
  /** What it is held to, where the option's own words do not say it. */
  applied?: string;
  searchable?: boolean;
  sorts?: boolean;
  onChange: (value: T) => void;
}): ListFilter {
  const all = options.flatMap((item) => ('options' in item ? item.options : [item]));
  const chosen = all.find((option) => option.value === value)?.label;
  return {
    key,
    label,
    applied: value === initial ? null : (applied ?? chosen ?? value),
    clear: () => onChange(initial),
    sorts,
    field: (
      <FormField label={label} about={about}>
        <Select
          value={value}
          onValueChange={onChange}
          options={options}
          // An address may name one that is not offered.
          placeholder={value}
          searchable={searchable}
          className="ui-input w-full px-3"
        />
      </FormField>
    ),
  };
}

/** Applies once typing pauses, or at once with Enter and when its panel closes. */
function WordsField({
  value,
  onChange,
  ...field
}: {
  id?: string;
  label: string;
  value: string;
  placeholder?: string;
  maxLength?: number;
  onChange: (value: string) => void;
}) {
  const [text, type, searchNow] = useSearchText(value, onChange);
  const leave = useRef(searchNow);
  useEffect(() => {
    leave.current = searchNow;
  });
  useEffect(() => () => leave.current(), []);
  return (
    <SearchField
      {...field}
      value={text}
      onChange={type}
      onKeyDown={(event) => {
        if (event.key === 'Enter') searchNow();
      }}
      className="w-full"
    />
  );
}

/** Words that one part of the row has. */
export function textFilter({
  key,
  label,
  about,
  value,
  placeholder,
  maxLength,
  onChange,
}: {
  key: string;
  label: string;
  about?: ReactNode;
  value: string;
  placeholder?: string;
  maxLength?: number;
  onChange: (value: string) => void;
}): ListFilter {
  return {
    key,
    label,
    applied: value || null,
    clear: () => onChange(''),
    field: (
      <FormField label={label} about={about}>
        <WordsField
          label={label}
          value={value}
          placeholder={placeholder}
          maxLength={maxLength}
          onChange={onChange}
        />
      </FormField>
    ),
  };
}

/** One that a link set, such as the account whose rows are shown. It can only be removed. */
export function linkFilter({
  key,
  label,
  applied,
  pending,
  onRemove,
}: {
  key: string;
  label: string;
  applied: ReactNode;
  pending?: boolean;
  onRemove: () => void;
}): ListFilter {
  return { key, label, applied, pending, clear: onRemove };
}
