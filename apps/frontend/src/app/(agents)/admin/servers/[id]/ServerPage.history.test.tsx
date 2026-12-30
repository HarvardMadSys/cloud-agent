// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { getComputeOperations } from '@/lib/api/compute';
import { deferred } from '@/test/deferred';

import { answerPool, host, managed, mocked, pool, resetCalls } from '../poolTestFixtures';
import { openServer, serverShown } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

function entry(id: number, action: string, over: Partial<AdminAuditLogEntry> = {}) {
  return {
    id,
    action,
    category: 'servers',
    kind: 'change',
    actor_id: 'admin:admin',
    actor_type: 'admin',
    actor_account_id: 'ada',
    actor_label: 'ada@example.test',
    actor_deleted: false,
    actor_erased: false,
    admin_ip: null,
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'host',
    target_id: 'runner-a',
    target_label: null,
    details: { host: 'runner-a' },
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: '2026-10-04T08:00:00Z',
    ...over,
  } as AdminAuditLogEntry;
}

interface Page {
  entries: AdminAuditLogEntry[];
  next_before?: number;
}

/** Answers the audit log for each target, from the row a page is read `before`. */
function answerLog(pages: Record<string, Record<number | 'first', Page>>) {
  mocked.audit.mockImplementation(
    async ({ target, before }: { target: { id: string }; before: number | null }) => {
      const { entries, next_before = null } = pages[target.id][before ?? 'first'];
      return { entries, next_before, write_failures: { count: 0, latest_at: null } };
    },
  );
}

const what = () =>
  within(screen.getByRole('table'))
    .getAllByRole('rowheader')
    // Without who did it, which a phone shows in the same cell.
    .map((cell) => cell.textContent?.replace(/ada@example\.test.*$/, ''));

beforeEach(resetCalls);
afterEach(cleanup);

describe("a server's history", () => {
  it('reads what was done to the server and to its hosts, newest first', async () => {
    answerPool(pool([host()]), [managed()]);
    answerLog({
      'resource-a': {
        first: {
          entries: [
            entry(4, 'agent.compute.allocation.policy', {
              target_type: 'compute_server',
              target_id: 'resource-a',
              details: {},
            }),
          ],
        },
      },
      'runner-a': {
        first: {
          entries: [
            entry(6, 'agent.runner_host.undrain'),
            entry(2, 'agent.runner_host.drain', { outcome: 'refused', success: false }),
          ],
        },
      },
    });
    openServer('resource-a', 'history');
    await waitFor(() =>
      expect(what()).toEqual([
        expect.stringMatching(/^Resumed/),
        expect.stringMatching(/lease/),
        expect.stringMatching(/^Paused.*Refused$/),
      ]),
    );
    expect(mocked.audit.mock.calls.map(([query]) => query)).toEqual([
      { target: { type: 'compute_server', id: 'resource-a' }, actors: 'all', before: null },
      { target: { type: 'host', id: 'runner-a' }, actors: 'all', before: null },
    ]);
    const [row] = screen.getAllByRole('rowheader');
    fireEvent.click(within(row).getByRole('button', { name: /^Resumed/ }));
    const drawer = screen.getByRole('dialog', { name: /^Resumed/ });
    expect(drawer).toHaveTextContent('host runner-a');
    expect(drawer).toHaveTextContent('agent.runner_host.undrain');
  });

  it('lists no row before the newer ones of another target were read', async () => {
    const box = { labels: { physical_host: 'gpu-box' } };
    answerPool(pool([host({ ...box, host: 'a' }), host({ ...box, host: 'b' })]));
    const drain = (id: number, name: string) =>
      entry(id, 'agent.runner_host.drain', { target_id: name, details: { host: name } });
    // The first page of `a` ends at 8, so 3 of `b` may have rows of `a` above it.
    answerLog({
      a: {
        first: { entries: [drain(9, 'a'), drain(8, 'a')], next_before: 8 },
        8: { entries: [drain(5, 'a')] },
      },
      b: {
        first: { entries: [drain(10, 'b'), drain(3, 'b')] },
        8: { entries: [drain(3, 'b')] },
      },
    });
    openServer('a', 'history');
    const hosts = () => what().map((text) => text?.at(-1));
    await waitFor(() => expect(hosts()).toEqual(['b', 'a', 'a']));
    fireEvent.click(screen.getByRole('button', { name: /more/i }));
    await waitFor(() => expect(hosts()).toEqual(['b', 'a', 'a', 'a', 'b']));
    expect(screen.queryByRole('button', { name: /more/i })).not.toBeInTheDocument();
  });

  it('says that no operation is there only once they were read', async () => {
    answerPool(pool([host()]), [managed()]);
    const read = deferred<{ operations: [] }>();
    vi.mocked(getComputeOperations).mockReturnValue(read.promise);
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    openServer('resource-a', 'history');
    // An answer that hangs does not hold the page for ever.
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    await serverShown('CloudLab experiment');
    expect(screen.getByText('Loading operations…')).toBeInTheDocument();
    expect(screen.queryByText('No operations for this server.')).not.toBeInTheDocument();
    await act(async () => read.resolve({ operations: [] }));
    expect(screen.getByText('No operations for this server.')).toBeInTheDocument();
  });

  it('says that the operations could not be read', async () => {
    answerPool(pool([host()]), [managed()]);
    vi.mocked(getComputeOperations).mockRejectedValue(new Error('unavailable'));
    openServer('resource-a', 'history');
    await serverShown('CloudLab experiment');
    expect(screen.getByText('The operations could not be read.')).toBeInTheDocument();
    expect(screen.queryByText('No operations for this server.')).not.toBeInTheDocument();
  });

  it('waits for the operations of a managed server, whose stopped setup stands on top', async () => {
    answerPool(pool([host()]), [managed()]);
    const read = deferred<{ operations: [] }>();
    vi.mocked(getComputeOperations).mockReturnValue(read.promise);
    openServer('resource-a');
    await waitFor(() => expect(mocked.list).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByRole('heading', { name: 'CloudLab experiment' })).not.toBeInTheDocument();
    await act(async () => read.resolve({ operations: [] }));
    await serverShown('CloudLab experiment');
  });

  it('says that nothing is recorded, and what could not be read', async () => {
    const { showTab } = openServer('runner-a', 'history');
    expect(await screen.findByText('Nothing recorded for this server yet.')).toBeInTheDocument();
    showTab('overview');
    await serverShown();
    expect(screen.queryByText('Nothing recorded for this server yet.')).not.toBeInTheDocument();
  });
});
