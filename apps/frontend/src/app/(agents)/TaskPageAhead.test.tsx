// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { TASK_PAGE_ADDRESS, isUnknownTaskAddress } from '@/components/features/agents/taskAddress';
import { TaskPageAhead } from './TaskPageAhead';

const mocks = vi.hoisted(() => ({ prefetch: vi.fn(), recent: [] as string[] }));
vi.mock('next/navigation', () => {
  const router = { prefetch: mocks.prefetch };
  return { useRouter: () => router };
});
vi.mock('@/components/features/agents/AgentReadProvider', () => {
  const reads = {
    shownTasks: { recent: (limit: number) => mocks.recent.slice(0, limit) },
  };
  return { useAgentReads: () => reads };
});

beforeEach(() => {
  vi.useFakeTimers();
  mocks.prefetch.mockReset();
  mocks.recent = [];
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('asks for the task page once the new-task page is idle', () => {
  render(<TaskPageAhead />);
  expect(mocks.prefetch).not.toHaveBeenCalled();
  vi.runAllTimers();
  expect(mocks.prefetch).toHaveBeenCalledExactlyOnceWith(TASK_PAGE_ADDRESS);
  // The page draws a task there, not "Page not found".
  expect(isUnknownTaskAddress(TASK_PAGE_ADDRESS)).toBe(false);
});

it('asks for the routes of the tasks shown last instead, three at most', () => {
  mocks.recent = ['ajob_4', 'ajob_3', 'ajob_2', 'ajob_1'];
  render(<TaskPageAhead />);
  vi.runAllTimers();
  expect(mocks.prefetch.mock.calls).toEqual([['/ajob_4'], ['/ajob_3'], ['/ajob_2']]);
});

it('asks for nothing when the reader leaves first', () => {
  render(<TaskPageAhead />).unmount();
  vi.runAllTimers();
  expect(mocks.prefetch).not.toHaveBeenCalled();
});
