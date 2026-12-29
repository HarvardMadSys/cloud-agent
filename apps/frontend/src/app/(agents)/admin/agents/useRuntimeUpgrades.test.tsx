// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getRuntimeUpgrades,
  requestRuntimeUpgrade,
  type RuntimeUpgrades,
} from '@/lib/api/adminRuntimeUpgrades';
import { deferred } from '@/test/deferred';
import { STALLED_READ_MS } from '@/lib/usePoll';
import { useRuntimeUpgrades } from './useRuntimeUpgrades';

vi.mock('@/lib/api/adminRuntimeUpgrades', () => ({
  getRuntimeUpgrades: vi.fn(),
  requestRuntimeUpgrade: vi.fn(),
}));

function upgrades(state: string): RuntimeUpgrades {
  return {
    runtimes: [{ runtime: 'codex', upgrade: { state } }],
    registry_waiting_on: [],
  } as unknown as RuntimeUpgrades;
}

function show() {
  return renderHook(() => useRuntimeUpgrades({ onAccessDenied: vi.fn(), onUpdated: vi.fn() }));
}

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

it('waits for a read slower than its tick, and shows its answer', async () => {
  const slow = deferred<RuntimeUpgrades>();
  vi.mocked(getRuntimeUpgrades)
    .mockResolvedValueOnce(upgrades('downloading'))
    .mockReturnValueOnce(slow.promise)
    .mockResolvedValue(upgrades('downloading'));
  const { result } = show();
  await pass(0);
  // Every three seconds while a version downloads.
  await pass(30_000);
  expect(getRuntimeUpgrades).toHaveBeenCalledTimes(2);
  await act(async () => slow.resolve(upgrades('updated')));
  expect(result.current.items?.[0].upgrade?.state).toBe('updated');
});

it('replaces a read that has not answered within the limit', async () => {
  vi.mocked(getRuntimeUpgrades)
    .mockResolvedValueOnce(upgrades('downloading'))
    .mockReturnValueOnce(deferred<RuntimeUpgrades>().promise)
    .mockResolvedValue(upgrades('updated'));
  const { result } = show();
  await pass(0);
  await pass(3_000 + STALLED_READ_MS);
  expect(getRuntimeUpgrades).toHaveBeenCalledTimes(3);
  expect(result.current.items?.[0].upgrade?.state).toBe('updated');
});

it('drops a poll sent before an update, and polls again after it', async () => {
  const poll = deferred<RuntimeUpgrades>();
  vi.mocked(getRuntimeUpgrades)
    .mockResolvedValueOnce(upgrades('downloading'))
    .mockReturnValueOnce(poll.promise)
    .mockResolvedValue(upgrades('downloading'));
  vi.mocked(requestRuntimeUpgrade).mockResolvedValue(upgrades('downloading'));
  const { result } = show();
  await pass(0);
  await pass(3_000);
  await act(async () => void (await result.current.update('codex', '1.0.0')));
  await act(async () => poll.resolve(upgrades('failed')));
  expect(result.current.items?.[0].upgrade?.state).toBe('downloading');
  await pass(3_000);
  expect(getRuntimeUpgrades).toHaveBeenCalledTimes(3);
});

it('reads again after an update that was refused', async () => {
  const poll = deferred<RuntimeUpgrades>();
  vi.mocked(getRuntimeUpgrades)
    .mockResolvedValueOnce(upgrades('downloading'))
    .mockReturnValueOnce(poll.promise)
    .mockResolvedValue(upgrades('failed'));
  vi.mocked(requestRuntimeUpgrade).mockRejectedValue(new Error('No such release'));
  const { result } = show();
  await pass(0);
  await pass(3_000);
  await act(async () => {
    await expect(result.current.update('codex', '1.0.0')).rejects.toThrow('No such release');
  });
  expect(result.current.items?.[0].upgrade?.state).toBe('failed');
});
