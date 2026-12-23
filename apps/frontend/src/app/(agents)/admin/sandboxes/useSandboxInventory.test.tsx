// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { getAdminSandboxes } from '@/lib/api/adminSandboxes';
import { setPageHidden } from '@/test/pageVisibility';

import { ADMIN_UNANSWERED_CHANGE_MS } from '../adminReads';
import { changeUnderWay } from '../changeUnderWay';
import { useSandboxInventory } from './useSandboxInventory';

vi.mock('@/lib/api/adminSandboxes', () => ({ getAdminSandboxes: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it('does not poll a hidden tab and resumes with a delta rather than a full walk', async () => {
  vi.useFakeTimers();
  let hidden = false;
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  vi.mocked(getAdminSandboxes).mockResolvedValue({
    mode: 'delta',
    sandboxes: [],
    total_count: null,
    observed_at: '2026-10-22T00:00:00Z',
    next_cursor: null,
    change_cursor: 'latest',
  });
  const options = {
    revision: 0,
    stateFilter: 'running' as const,
    includeArchived: false,
    denied: false,
    denyAccess: vi.fn(),
    autoRefreshRef: { current: true },
    batchBusyRef: { current: false },
    setLoading: vi.fn(),
    setError: vi.fn(),
    setSnapshot: vi.fn(),
  };
  renderHook(() => useSandboxInventory(options));
  await act(async () => {
    await Promise.resolve();
  });
  expect(getAdminSandboxes).toHaveBeenCalledTimes(1);
  hidden = true;
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300_000);
  });
  expect(getAdminSandboxes).toHaveBeenCalledTimes(1);
  hidden = false;
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(getAdminSandboxes).toHaveBeenCalledTimes(2);
  expect(getAdminSandboxes).toHaveBeenLastCalledWith(
    { limit: 200, sync: true, cursor: 'latest' },
    expect.any(AbortSignal),
  );
});

it('reads the list again once a change under way when it opened has ended', async () => {
  vi.useFakeTimers();
  const end = changeUnderWay();
  vi.mocked(getAdminSandboxes).mockClear().mockResolvedValue({
    mode: 'delta',
    sandboxes: [],
    total_count: null,
    observed_at: '2026-10-22T00:00:00Z',
    next_cursor: null,
    change_cursor: 'latest',
  });
  const options = {
    revision: 0,
    stateFilter: 'running' as const,
    includeArchived: false,
    denied: false,
    denyAccess: vi.fn(),
    autoRefreshRef: { current: true },
    batchBusyRef: { current: false },
    setLoading: vi.fn(),
    setError: vi.fn(),
    setSnapshot: vi.fn(),
  };
  renderHook(() => useSandboxInventory(options));
  // A read waits for the change only so long.
  await act(() => vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS));
  expect(getAdminSandboxes).toHaveBeenCalledTimes(1);
  await act(async () => end());
  expect(getAdminSandboxes).toHaveBeenCalledTimes(2);
});

it('reads the list once a tab opened in the background is shown, also with auto refresh off', async () => {
  vi.useFakeTimers();
  vi.mocked(getAdminSandboxes).mockClear();
  const options = {
    revision: 0,
    stateFilter: 'stopped' as const,
    includeArchived: false,
    denied: false,
    denyAccess: vi.fn(),
    autoRefreshRef: { current: false },
    batchBusyRef: { current: false },
    setLoading: vi.fn(),
    setError: vi.fn(),
    setSnapshot: vi.fn(),
  };
  setPageHidden(true);
  renderHook(() => useSandboxInventory(options));
  expect(getAdminSandboxes).not.toHaveBeenCalled();
  await act(async () => setPageHidden(false));
  expect(getAdminSandboxes).toHaveBeenCalledTimes(1);
  await act(() => vi.advanceTimersByTimeAsync(90_000));
  expect(getAdminSandboxes).toHaveBeenCalledTimes(1);
});
