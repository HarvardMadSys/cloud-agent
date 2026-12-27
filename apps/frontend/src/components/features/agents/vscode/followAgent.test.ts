// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAgentJobThread, type AgentThreadApi } from '@/lib/api/agents';
import { setPageHidden } from '@/test/pageVisibility';

import { followAgent } from './followAgent';

vi.mock('@/lib/api/agents');

const newest = (turn_no: number, revision: number, state = 'succeeded') =>
  vi.mocked(getAgentJobThread).mockResolvedValue({
    jobs: [
      { turn_no, revision, state, conversation_state: state === 'running' ? 'running' : 'idle' },
    ],
  } as AgentThreadApi);

const refresh = vi.fn(async () => {});
let stop: () => void;

beforeEach(async () => {
  vi.useFakeTimers();
  setPageHidden(false);
  refresh.mockClear();
  newest(1, 4);
  stop = followAgent('ajob_1', refresh);
  await vi.advanceTimersByTimeAsync(0);
  refresh.mockClear();
});
afterEach(() => {
  stop();
  setPageHidden(false);
  vi.useRealTimers();
});

it('leaves the workspace alone while nothing runs', async () => {
  await vi.advanceTimersByTimeAsync(60_000);
  expect(getAgentJobThread).toHaveBeenLastCalledWith('ajob_1', { limit: 1 });
  expect(refresh).not.toHaveBeenCalled();
});

it('reads the workspace while a turn runs, and once more when it has finished', async () => {
  newest(2, 1, 'running');
  await vi.advanceTimersByTimeAsync(15_000);
  expect(refresh).toHaveBeenCalledTimes(3);
  newest(2, 2);
  await vi.advanceTimersByTimeAsync(15_000);
  expect(refresh).toHaveBeenCalledTimes(4);
});

it('reads the workspace once after a turn that ran while the page was hidden', async () => {
  setPageHidden(true);
  newest(2, 7);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(refresh).not.toHaveBeenCalled();
  setPageHidden(false);
  await vi.advanceTimersByTimeAsync(15_000);
  expect(refresh).toHaveBeenCalledOnce();
});
