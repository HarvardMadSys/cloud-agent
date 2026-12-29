// Answers of the Usage page's read, and what its tests look for on the page.

import { screen, within } from '@testing-library/react';
import { vi } from 'vitest';

import {
  getAdminUsage,
  type AdminUsage,
  type AdminUsageAggregate,
  type AdminUsageBreakdown,
  type AdminUsageFilters,
} from '@/lib/api/adminUsage';

export function aggregate(overrides: Partial<AdminUsageAggregate> = {}): AdminUsageAggregate {
  return {
    run_count: 4,
    totals: {
      tokens_in: 40_086,
      tokens_out: 413,
      cache_read: 19_712,
      cache_write: null,
      reasoning: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 2,
      reasoning: 4,
    },
    status_counts: { available: 4, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    ...overrides,
  };
}

export function reporting(input: number, overrides: Partial<AdminUsageAggregate> = {}) {
  return aggregate({ totals: { ...aggregate().totals!, tokens_in: input }, ...overrides });
}

export function breakdown(
  groups: { key: string | null; usage?: AdminUsageAggregate }[],
  other: AdminUsageAggregate | null = null,
  groupCount?: number,
): AdminUsageBreakdown {
  return {
    // How many groups exist before the first twenty are taken.
    group_count: groupCount ?? groups.length,
    groups: groups.map((group) => ({ key: group.key, usage: group.usage ?? aggregate() })),
    other: other ? { key: null, usage: other } : null,
  };
}

export function usage(overrides: Partial<AdminUsage> = {}): AdminUsage {
  return {
    summary: aggregate(),
    days: [
      {
        date: '2026-09-03',
        since: '2026-09-03T00:00:00Z',
        until: '2026-09-04T00:00:00Z',
        usage: aggregate(),
      },
      {
        date: '2026-09-04',
        since: '2026-09-04T00:00:00Z',
        until: '2026-09-04T09:00:00Z',
        usage: aggregate({ run_count: 0, totals: null }),
      },
    ],
    by_user: breakdown([
      { key: 'owner-one', usage: reporting(30_000, { run_count: 3 }) },
      { key: 'owner-two', usage: reporting(10_086, { run_count: 1 }) },
    ]),
    by_model: breakdown(
      [
        { key: 'model-a', usage: reporting(32_000, { run_count: 2 }) },
        { key: null, usage: aggregate({ run_count: 1, totals: null }) },
      ],
      reporting(8_086, { run_count: 1 }),
      22,
    ),
    accounts: {},
    provided_cost: null,
    ...overrides,
  };
}

/** The page's figures are there. */
export async function loaded() {
  await screen.findByRole('group', { name: 'Chart' });
}

export function ranked(ranking: HTMLElement): HTMLElement[] {
  return within(ranking).getAllByRole('row').slice(1);
}

/** Without the comparison reads: a comparison ends where the selection it belongs to starts. */
export function reads(): AdminUsageFilters[] {
  const calls = vi.mocked(getAdminUsage).mock.calls.map(([filters]) => filters);
  return calls.filter((filters) => !calls.some((other) => other.since === filters.until));
}

export function answer(current: AdminUsage, previous: AdminUsage | Error) {
  vi.mocked(getAdminUsage).mockImplementation(async (filters) => {
    const calls = vi.mocked(getAdminUsage).mock.calls.map(([f]) => f);
    const comparison = calls.some((other) => other.since === filters.until);
    if (!comparison) return current;
    if (previous instanceof Error) throw previous;
    return previous;
  });
}

export function headline(label: string): HTMLElement {
  const term = screen.getAllByRole('term').find((element) => element.textContent === label);
  const value = term?.nextElementSibling;
  if (!value) throw new Error(`no headline ${label}`);
  return value as HTMLElement;
}

export function params(href: string | null): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(href!.slice(href!.indexOf('?') + 1)));
}
