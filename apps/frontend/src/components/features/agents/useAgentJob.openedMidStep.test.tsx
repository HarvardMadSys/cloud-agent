// @vitest-environment jsdom
import { liveTurn, serveTurn } from '@/test/turnReads';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { streamAgentJob, type AgentThreadEventApi } from '@/lib/api/agents';
import { event, flushStream } from '@/test/agentStreamTestHelpers';
import { useAgentJob } from './useAgentJob';

afterEach(cleanup);

/** The stream sends an event without the turn it belongs to, which a read names. */
const frame = ({ job_id: _job, turn_no: _turn, ...row }: AgentThreadEventApi) => row;

/** The rows of a turn opened when it had stored `read`, once `streamed` has followed. */
async function rowsOf(read: AgentThreadEventApi[], streamed: AgentThreadEventApi[]) {
  serveTurn(liveTurn(), read);
  const { result, unmount } = renderHook(() => useAgentJob('live-job'));
  await waitFor(() => expect(result.current.loading).toBe(false));
  const { onEvent } = vi.mocked(streamAgentJob).mock.lastCall![1];
  act(() => streamed.forEach((row) => onEvent(frame(row))));
  await flushStream();
  const rows = result.current.job!.events;
  unmount();
  return rows;
}

const codex = (id: number, method: string, params: Record<string, unknown>) =>
  event(id, 'raw', { protocol: 'codex-app-server', notification: { method, params } });
const wait = (id: number, method: string, status: string) =>
  codex(id, method, {
    item: { type: 'collabAgentToolCall', id: 'call-1', tool: 'wait', status, agentsStates: {} },
  });
const reasoning = (id: number, delta: string) =>
  codex(id, 'item/reasoning/summaryTextDelta', { itemId: 'rs_1', summaryIndex: 0, delta });

it.each([
  [
    'a call that ends',
    [wait(1, 'item/started', 'inProgress'), wait(2, 'item/completed', 'completed')],
    [{ kind: 'tool_use', tool: 'wait', resultState: 'received' }],
  ],
  [
    'reasoning that goes on',
    [reasoning(1, 'First half, '), reasoning(2, 'second half.')],
    [{ kind: 'thinking', text: 'First half, second half.' }],
  ],
  [
    'reasoning that ends',
    [
      reasoning(1, 'First half, '),
      reasoning(2, 'second half.'),
      event(3, 'thinking', { text: 'First half, second half.', native_item_id: 'rs_1' }),
    ],
    [{ kind: 'thinking', text: 'First half, second half.' }],
  ],
])('shows a step once when its turn is opened halfway through it: %s', async (_, events, rows) => {
  const opened = await rowsOf(events.slice(0, 1), events.slice(1));
  expect(opened).toMatchObject(rows);
  expect(opened).toEqual(await rowsOf(events, []));
});
