import { type Page } from '@playwright/test';

const DAY_MS = 86_400_000;
const iso = (time: number) => new Date(time).toISOString();

export const USAGE_USERS = [
  '01JF8Z6Q3V0R5K7N2M4P6T8W9Y',
  'a-very-long-account-identifier-for-a-visiting-researcher',
  '01JF8Z6Q3V0R5K7N2M4P6T8WAB',
];
export const USAGE_MODELS = ['claude-sonnet-4-5-20250929', 'anthropic/claude-opus-4-1-thinking'];

function aggregate(runs: number, tokensIn = runs * 40_000) {
  return {
    run_count: runs,
    totals: {
      tokens_in: tokensIn,
      tokens_out: Math.round(tokensIn / 40),
      cache_read: Math.round(tokensIn / 2),
      cache_write: null,
      reasoning: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 0,
      reasoning: 0,
    },
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
  };
}

function ranked(keys: string[], total: number) {
  return {
    group_count: total,
    groups: keys.map((key, index) => ({ key, usage: aggregate(200 - index * 60) })),
    other: total > keys.length ? { key: null, usage: aggregate(30) } : null,
  };
}

function usage(since: string, until: string, previous: boolean) {
  const runs = previous ? 7 : 490;
  return {
    summary: aggregate(runs, previous ? 700 : runs * 40_000),
    days: Array.from({ length: 7 }, (_, index) => {
      const start = Date.parse(since) + index * DAY_MS;
      return {
        date: iso(start).slice(0, 10),
        since: iso(start),
        until: iso(Math.min(start + DAY_MS, Date.parse(until))),
        usage: aggregate(previous ? 1 : 40 + index * 10),
      };
    }),
    by_user: ranked(USAGE_USERS, 24),
    by_model: ranked(USAGE_MODELS, 2),
    accounts: {
      [USAGE_USERS[0]]: { status: 'active', admission: 'approved' },
      [USAGE_USERS[1]]: { status: 'suspended', admission: 'revoked' },
      [USAGE_USERS[2]]: { status: 'active', admission: 'revoked' },
    },
    provided_cost: {
      first_day: since.slice(0, 10),
      last_day: until.slice(0, 10),
      cost_microusd: previous ? 120_000 : 48_315_250,
      requests: previous ? 3 : 2_210,
      estimated_requests: 0,
      unpriced_requests: 0,
      by_user: previous
        ? {}
        : { [USAGE_USERS[0]]: 21_400_000, [USAGE_USERS[1]]: 12_915_250, [USAGE_USERS[2]]: 4_000 },
      by_model: previous ? {} : { [USAGE_MODELS[0]]: 48_315_250 },
      by_day: costOfDays(since, until),
      previous: {
        ...daysBefore(since, until),
        cost_microusd: 120_000,
        requests: 3,
        unpriced_requests: 0,
      },
    },
  };
}

/** 48,315,250 in all, from a day that starts before the window to today. */
function costOfDays(since: string, until: string) {
  const first = Date.parse(since.slice(0, 10));
  const amounts = [7_133_250, 0, 4_000, 9_820_000, 12_458_000, 11_400_000, 7_500_000];
  const count = (Date.parse(until.slice(0, 10)) - first) / DAY_MS + 1;
  return Array.from({ length: count }, (_, index) => ({
    date: iso(first + index * DAY_MS).slice(0, 10),
    cost_microusd: amounts[index] ?? 0,
    requests: amounts[index] ? 88 * (index + 1) : 0,
    unpriced_requests: 0,
  }));
}

function daysBefore(since: string, until: string) {
  const first = Date.parse(since.slice(0, 10));
  const count = (Date.parse(until.slice(0, 10)) - first) / DAY_MS + 1;
  return {
    first_day: iso(first - count * DAY_MS).slice(0, 10),
    last_day: iso(first - DAY_MS).slice(0, 10),
  };
}

export type UsageAnswer = ReturnType<typeof usage>;

/** The answer to a usage read, by the window its address asks for. */
export function usageAnswer(params: URLSearchParams): { answer: UsageAnswer; previous: boolean } {
  const since = params.get('since') ?? iso(Date.now() - 7 * DAY_MS);
  const until = params.get('until') ?? iso(Date.now());
  const previous = Date.parse(until) < Date.now() - DAY_MS;
  return { answer: usage(since, until, previous), previous };
}

/** `edit` changes an answer before it is sent; routed again, it takes over. */
export async function routeAdminUsage(
  page: Page,
  edit?: (answer: UsageAnswer, previous: boolean) => void,
) {
  await page.route('**/api/admin/agent/usage?*', (route) => {
    const { answer, previous } = usageAnswer(new URL(route.request().url()).searchParams);
    edit?.(answer, previous);
    return route.fulfill({ json: answer });
  });
}

export async function asUsageAdministrator(page: Page) {
  await page.route('**/api/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [],
        values: {},
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await routeAdminUsage(page);
}
