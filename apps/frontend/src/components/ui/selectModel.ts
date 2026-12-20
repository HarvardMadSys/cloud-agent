// The options of the shared Select as one flat list, and the rules its menu
// follows over them: which options a query shows, which one is active, where a
// key moves it, and which option typed letters reach.

import type { KeyboardEvent } from 'react';

interface SelectOption<T extends string = string> {
  value: T;
  label: string;
  disabled?: boolean;
}

interface SelectGroup<T extends string = string> {
  label: string;
  options: readonly SelectOption<T>[];
}

export type SelectItem<T extends string = string> = SelectOption<T> | SelectGroup<T>;

export interface Entry<T extends string> extends SelectOption<T> {
  index: number;
  group?: string;
}

const PAGE = 10;
/** Keys that open a closed menu, and the option each opens on. */
export const OPENING_KEYS: Partial<Record<string, 'value' | 'first' | 'last'>> = {
  ArrowDown: 'value',
  ArrowUp: 'value',
  Home: 'first',
  End: 'last',
};

export function flatten<T extends string>(items: readonly SelectItem<T>[]): Entry<T>[] {
  const entries: Entry<T>[] = [];
  for (const item of items) {
    if ('options' in item) {
      for (const option of item.options)
        entries.push({ ...option, index: entries.length, group: item.label });
    } else entries.push({ ...item, index: entries.length });
  }
  return entries;
}

/** Consecutive entries of one group, rendered under its heading. */
export function sections<T extends string>(entries: Entry<T>[]) {
  const result: { group?: string; entries: Entry<T>[] }[] = [];
  for (const entry of entries) {
    const last = result.at(-1);
    if (last && last.group === entry.group) last.entries.push(entry);
    else result.push({ group: entry.group, entries: [entry] });
  }
  return result;
}

/**
 * The option a typed prefix reaches. Repeating one letter steps through the
 * options that start with it, as a native select does.
 */
export function typeaheadMatch<T extends string>(
  entries: Entry<T>[],
  from: number,
  text: string,
): Entry<T> | undefined {
  const needle = text.toLocaleLowerCase();
  const repeated = [...needle].every((character) => character === needle[0]);
  const prefix = repeated ? needle[0] : needle;
  const start = repeated ? from + 1 : Math.max(from, 0);
  for (let step = 0; step < entries.length; step += 1) {
    const entry = entries[(start + step) % entries.length];
    if (entry.label.toLocaleLowerCase().startsWith(prefix)) return entry;
  }
  return undefined;
}

export function moveTarget(key: string, position: number, count: number): number | null {
  if (key === 'ArrowDown') return Math.min(count - 1, position + 1);
  if (key === 'ArrowUp') return Math.max(0, position < 0 ? count - 1 : position - 1);
  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;
  if (key === 'PageDown') return Math.min(count - 1, Math.max(position, 0) + PAGE);
  if (key === 'PageUp') return Math.max(0, position - PAGE);
  return null;
}

export function printable(event: KeyboardEvent): boolean {
  return event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey;
}

/** What the visible menu offers for a query, and which option is active. */
export function menuView<T extends string>(
  entries: Entry<T>[],
  searchable: boolean,
  query: string,
  active: string | null,
) {
  const needle = searchable ? query.trim().toLocaleLowerCase() : '';
  const matches = needle
    ? entries.filter((entry) => entry.label.toLocaleLowerCase().includes(needle))
    : entries;
  const enabled = matches.filter((entry) => !entry.disabled);
  const current = enabled.find((entry) => entry.value === active) ?? enabled[0];
  return { matches, enabled, current, position: current ? enabled.indexOf(current) : -1 };
}

/** The option a menu opens on: the chosen one, else the first or last it can choose. */
export function startValue<T extends string>(
  entries: Entry<T>[],
  value: T,
  initial: 'first' | 'last' | 'value',
): T | null {
  const choices = entries.filter((entry) => !entry.disabled);
  if (initial === 'last') return choices.at(-1)?.value ?? null;
  const selected = choices.find((entry) => entry.value === value);
  return (initial === 'value' && selected ? selected : choices[0])?.value ?? null;
}
