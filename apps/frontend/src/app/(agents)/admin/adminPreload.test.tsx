// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fetchWithAuth } from '@/lib/api/client';
import { deferred } from '@/test/deferred';

import { sessions } from './reads/activity';
import { auditLog } from './reads/audit';
import { startups } from './reads/startups';
import { people } from './reads/users';
import { preloadAdminPages } from './adminPreload';
import { selectionFromQuery } from './activity/filters';
import {
  listFilters,
  NO_STARTUP_SELECTION,
  rangeOf,
} from './measurements/startups/startupSelection';
import { CHANGES_SETTLED_MS, usePreloadedAdminPages } from './usePreloadedAdminPages';

vi.unmock('@/lib/api/compute');
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin',
}));

/** Read by the pages that show them: each adds up many records, or asks another service. */
const NOT_AHEAD = [/\/usage$/, /\/summary$/, /\/database-tools$/, /\/runtime-upgrades/];

type Sent = { path: string; answer: (body: unknown, status?: number) => void };
let sent: Sent[] = [];
beforeEach(() => {
  sent = [];
  vi.stubGlobal('fetch', (input: string) => {
    const response = deferred<Response>();
    sent.push({
      path: new URL(input, 'http://app').pathname,
      answer: (body, status = 200) => response.resolve(Response.json(body, { status })),
    });
    return response.promise;
  });
});
afterEach(cleanup);

const ANSWERS: Record<string, unknown> = {
  '/accounts': { accounts: [], total: 0, counts: {} },
  '/audit-log': { entries: [], next_before: null },
  '/startups': { startups: [], next_cursor: null },
  '/sandboxes': { mode: 'delta', sandboxes: [], change_cursor: 'c', next_cursor: null },
};
/** Answers each request as it comes, until none is sent any more. The most there were at once. */
async function answerAll(status = 200) {
  let most = 0;
  for (let done = 0; done < sent.length; done += 1) {
    most = Math.max(most, sent.length - done);
    const { path, answer } = sent[done];
    answer(Object.entries(ANSWERS).find(([end]) => path.endsWith(end))?.[1] ?? {}, status);
    await new Promise((resolve) => setTimeout(resolve));
  }
  return most;
}
const asked = (path: string) => sent.filter((request) => request.path.endsWith(path)).length;

describe('reading the admin pages ahead', () => {
  it('sends three at a time, and keeps what each page opens with', async () => {
    preloadAdminPages('admin');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    expect(await answerAll()).toBeLessThanOrEqual(3);
    expect(people.last('admin', '', 0)).not.toBeNull();
    expect(auditLog.last('admin', '')).not.toBeNull();
    const { days, filters } = selectionFromQuery('');
    expect(sessions.last('admin', days, filters)).not.toBeNull();
    const range = rangeOf(NO_STARTUP_SELECTION);
    expect(startups.last('admin', range, listFilters(NO_STARTUP_SELECTION), null)).not.toBeNull();
    // Measurements opens with Startup, which has nothing of the profiler.
    expect(sent.filter(({ path }) => /profiling|measurement/.test(path))).toEqual([]);
  });

  it('asks for nothing that is heavy for the control plane, or that it asks another service', async () => {
    preloadAdminPages('admin');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    await answerAll();
    expect(sent.length).toBeGreaterThan(20);
    for (const heavy of NOT_AHEAD)
      expect(sent.map(({ path }) => path).filter((path) => heavy.test(path))).toEqual([]);
  });

  it('stops once a request is refused', async () => {
    preloadAdminPages('admin');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    await answerAll(403);
    expect(sent).toHaveLength(3);
  });
});

describe('while Admin is open', () => {
  /** Runs what waits for the browser to be idle at once. */
  beforeEach(() => {
    vi.stubGlobal('requestIdleCallback', (task: () => void) => {
      task();
      return 0;
    });
    vi.stubGlobal('cancelIdleCallback', () => undefined);
  });

  it('reads the pages ahead again once changes have settled, and not after it is left', async () => {
    const { unmount } = renderHook(() => usePreloadedAdminPages());
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    await answerAll();
    expect(asked('/overview')).toBe(1);

    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const before = sent.length;
      const changed = fetchWithAuth('/admin/agent/runner-hosts/one', { method: 'PATCH' });
      sent.at(-1)!.answer({});
      await changed;
      await vi.advanceTimersByTimeAsync(CHANGES_SETTLED_MS / 2);
      expect(sent).toHaveLength(before + 1);
      await vi.advanceTimersByTimeAsync(CHANGES_SETTLED_MS);
      await vi.waitFor(() => expect(sent).toHaveLength(before + 4));

      unmount();
      const after = sent.length;
      // What was under way ends, and nothing follows it.
      sent.slice(-3).forEach(({ answer }) => answer({}));
      await vi.advanceTimersByTimeAsync(0);
      expect(sent).toHaveLength(after);
      const later = fetchWithAuth('/admin/agent/runner-hosts/one', { method: 'PATCH' });
      sent.at(-1)!.answer({});
      await later;
      await vi.advanceTimersByTimeAsync(CHANGES_SETTLED_MS * 2);
      expect(sent).toHaveLength(after + 1);
    } finally {
      vi.useRealTimers();
    }
  });
});
