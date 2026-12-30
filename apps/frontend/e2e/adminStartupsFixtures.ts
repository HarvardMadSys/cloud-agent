import type { Page } from '@playwright/test';

import {
  STARTUPS,
  startupPage,
  startupSummary,
  startupTrajectory,
} from '../src/app/(agents)/admin/measurements/startups/startupTestFixtures';
import type { AdminStartup } from '../src/lib/api/adminStartups';
import { routeAdmin } from './adminTabFixtures';

type Answer = object | number;

/** What the reads of startups are answered, each to be replaced by a test. A status refuses one. */
export interface Answers {
  summary?: (asked: URLSearchParams) => Answer;
  list?: (asked: URLSearchParams) => Answer;
  stages?: (attempt: number) => Answer;
}

const FILTERS = [
  'runtime',
  'runtime_version',
  'execution_profile',
  'path',
  'host',
  'state',
  'job_id',
  'thread_id',
  'attempt_id',
] as const satisfies readonly (keyof AdminStartup)[];

/** Those of the fixture that a request selects, as the control plane does. */
const matching = (asked: URLSearchParams) => {
  const kept = FILTERS.filter((name) => asked.has(name));
  const startups = STARTUPS.filter((row) =>
    kept.every((name) => String(row[name] ?? 'unknown') === asked.get(name)),
  );
  return startupPage({ startups });
};

const TOO_WIDE = {
  detail: { error: { type: 'window_too_wide', message: 'Choose a shorter period.' } },
};

/**
 * Answers every read of the page to an administrator. Returns what the reads of startups were
 * asked, which of the profiler there were, and all others.
 */
export async function routeStartups(
  page: Page,
  { summary = () => startupSummary(), list = matching, stages = startupTrajectory }: Answers = {},
  ready: (read: 'summary' | 'startups' | 'trajectory') => Promise<void> = async () => {},
) {
  const asked = {
    summary: [] as URLSearchParams[],
    list: [] as URLSearchParams[],
    profiler: [] as string[],
  };
  page.on('request', (request) => {
    const { pathname } = new URL(request.url());
    if (/\/api\/admin\/agent\/(measurement|profiling)/.test(pathname))
      asked.profiler.push(pathname);
  });
  const others = await routeAdmin(page);
  await page.route(/\/api\/admin\/agent\/(startups|runs\/[^/]+\/attempts\/)/, async (route) => {
    const { pathname, searchParams } = new URL(route.request().url());
    const attempt = /\/attempts\/(\d+)\/trajectory$/.exec(pathname);
    const read = attempt ? 'trajectory' : pathname.endsWith('/summary') ? 'summary' : 'startups';
    if (read === 'summary') asked.summary.push(searchParams);
    if (read === 'startups') asked.list.push(searchParams);
    const answers = { summary, startups: list, trajectory: () => stages(Number(attempt?.[1])) };
    const json = answers[read](searchParams);
    await ready(read);
    await (
      json === 422
        ? route.fulfill({ status: 422, json: TOO_WIDE })
        : typeof json === 'number'
          ? route.fulfill({ status: json, json: { detail: 'The database is away' } })
          : route.fulfill({ json })
    ).catch(() => undefined);
  });
  return { ...asked, others };
}
