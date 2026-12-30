'use client';

import { useEffect } from 'react';

import { isRecord } from '@/lib/record';
import { browserSetting } from '@/lib/storedSetting';

import type { ListView } from './ListToolbar';

/** How many digits each count of a list had, by the list and the view. */
type Digits = Record<string, Record<string, number>>;

function parse(saved: string | null): Digits {
  try {
    const kept: unknown = JSON.parse(saved ?? '{}');
    return isRecord(kept) ? (kept as Digits) : {};
  } catch {
    return {};
  }
}

const useDigits = browserSetting<Digits>('agents.admin.lists.digits', parse, JSON.stringify);

/** Before this browser has shown the list. */
const USUAL = 2;

/**
 * How many digits to hold room for until a view's rows are counted: as many as it had when this
 * browser last showed the list, so that the views after it stay where they are.
 */
export function useCountDigits(
  name: string | undefined,
  items: readonly Pick<ListView, 'value' | 'count'>[],
): (value: string) => number {
  const [digits, keep] = useDigits();
  const kept = name === undefined ? undefined : digits[name];
  const counted = items.flatMap(({ value, count }) =>
    count == null ? [] : [[value, String(count).length] as const],
  );
  const changed = counted.some(([value, now]) => kept?.[value] !== now);
  useEffect(() => {
    if (name !== undefined && changed)
      keep({ ...digits, [name]: { ...kept, ...Object.fromEntries(counted) } });
  });
  return (value) => {
    const known = kept?.[value];
    return typeof known === 'number' ? known : USUAL;
  };
}
