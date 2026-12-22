// What the control plane answers for the admin Usage page, for browser
// fixtures: a week whose comparison week had almost no turns, three ranked
// users of whom one is suspended and one has had access withdrawn, the rest
// added up as Other, and the provided models' recorded cost.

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
    attempt_count: runs,
    totals: {
      calls: null,
      tokens_in: tokensIn,
      tokens_out: Math.round(tokensIn / 40),
      cache_read: Math.round(tokensIn / 2),
      cache_write: null,
      reasoning: null,
      spent_usd: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 0,
      reasoning: 0,
      spent_usd: 0,
    },
    estimated_calls: 0,
    oldest_queried_at: iso(Date.now()),
    runs_with_snapshot: runs,
    missing_attempts: 0,
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    refreshing_runs: 0,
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
    schema_version: 2,
    source: 'runtime_reported',
    finalized: false,
    selection: {
      since,
      until,
      time_basis: 'job_created_at',
      day_timezone: 'UTC',
      model_basis: 'job_configured_model',
      user_id: null,
      model: null,
      runtime: null,
      repo: null,
    },
    generated_at: until,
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
      by_user: previous
        ? {}
        : { [USAGE_USERS[0]]: 21_400_000, [USAGE_USERS[1]]: 12_915_250, [USAGE_USERS[2]]: 4_000 },
      by_model: previous ? {} : { [USAGE_MODELS[0]]: 48_315_250 },
      previous: { ...daysBefore(since, until), cost_microusd: 120_000, requests: 3 },
    },
  };
}

/** As many UTC days as the window touches, ending the day before it starts. */
function daysBefore(since: string, until: string) {
  const first = Date.parse(since.slice(0, 10));
  const count = (Date.parse(until.slice(0, 10)) - first) / DAY_MS + 1;
  return {
    first_day: iso(first - count * DAY_MS).slice(0, 10),
    last_day: iso(first - DAY_MS).slice(0, 10),
  };
}

/** The Usage page's answer for one window. */
export type UsageAnswer = ReturnType<typeof usage>;

/**
 * Answer the Usage page's reads: the window asked for, and the one before it.
 * `edit` changes an answer before it is sent; routed again, it takes over.
 */
export async function routeAdminUsage(
  page: Page,
  edit?: (answer: UsageAnswer, previous: boolean) => void,
) {
  await page.route('**/api/admin/agent/usage?*', (route) => {
    const params = new URL(route.request().url()).searchParams;
    const since = params.get('since') ?? iso(Date.now() - 7 * DAY_MS);
    const until = params.get('until') ?? iso(Date.now());
    // The comparison window ends where the one on screen starts.
    const previous = Date.parse(until) < Date.now() - DAY_MS;
    const answer = usage(since, until, previous);
    edit?.(answer, previous);
    return route.fulfill({ json: answer });
  });
}

/** The session and settings an administrator's pages read first. */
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
