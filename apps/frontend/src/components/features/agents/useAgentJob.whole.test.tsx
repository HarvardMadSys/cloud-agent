// @vitest-environment jsdom
import { liveTurn, serveTurn } from '@/test/turnReads';
import { event } from '@/test/agentStreamTestHelpers';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { listAllAgentThreadEvents, type AgentThreadEventApi } from '@/lib/api/agents';
import { useAgentJob } from './useAgentJob';

afterEach(cleanup);

const piece = (id: number) =>
  event(id, 'raw', { protocol: 'reply-preview', preview_id: 'a', delta: `piece ${id}` });
const answer = event(4, 'message', { preview_id: 'a', text: 'The answer' });
const log: AgentThreadEventApi[] = [piece(1), piece(2), piece(3), answer];

it('reads the pieces of finished answers once a reader wants the stored records', async () => {
  serveTurn(liveTurn({ state: 'succeeded', conversation_state: 'idle' }));
  vi.mocked(listAllAgentThreadEvents).mockImplementation(
    async (_jobId, { after = 0, whole } = {}) =>
      log.filter(({ id }) => id > after && (whole || id === 1 || id === 4)),
  );
  const ids = () => result.current.events.map(({ id }) => id);

  const { result } = renderHook(() => useAgentJob('live-job'));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(ids()).toEqual([1, 4]);

  act(() => result.current.readWhole());
  expect(ids()).toEqual([1, 4]);
  expect(result.current.loading).toBe(true);
  await waitFor(() => expect(ids()).toEqual([1, 2, 3, 4]));
  await waitFor(() => expect(result.current.loading).toBe(false));

  // Later reads go on from the whole log, and asking again reads nothing.
  const reads = vi.mocked(listAllAgentThreadEvents).mock.calls.length;
  act(() => result.current.readWhole());
  expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(reads);
  act(() => result.current.reload());
  await waitFor(() => expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(reads + 1));
  expect(vi.mocked(listAllAgentThreadEvents).mock.lastCall?.[1]).toMatchObject({
    after: 4,
    whole: true,
  });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(ids()).toEqual([1, 2, 3, 4]);
});
