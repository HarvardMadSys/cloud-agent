// @vitest-environment jsdom
import { liveTurn } from '@/test/turnReads';
import { deferred } from '@/test/deferred';
import { event, stayOpen } from '@/test/agentStreamTestHelpers';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobThread,
  listAgentThreadEvents,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentThreadApi,
  type AgentThreadEventApi,
  type AgentThreadEventsPage,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { AgentReadProvider } from './AgentReadProvider';
import { EVENTS_WAIT_MS } from './earlyEvents';
import { useAgentJob } from './useAgentJob';

// A task opened for the first time asks for its events beside its row. What an ended turn shows
// with them, and what still waits for the read after the row.

const ended = liveTurn({ state: 'succeeded', conversation_state: 'idle' });
const said = (id: number, text: string) => event(id, 'message', { text });
const FIRST = said(1, 'First');
const SECOND = said(2, 'Second');
const pageOf = (...events: AgentThreadEventApi[]): AgentThreadEventsPage => ({
  events,
  next_cursor: events.at(-1)?.id ?? 0,
});

/** A page as long as a page can be, so that more events may follow it. */
const FULL = pageOf(...Array.from({ length: 1000 }, (_, at) => ({ ...FIRST, id: at + 1 })));

let page: ReturnType<typeof useAgentJob>;
/** What every render showed. */
let drawn: string[];

function Page() {
  page = useAgentJob(ended.id);
  const lines = page.events.map(({ payload }) => String(payload?.text)).join();
  drawn.push(page.job ? `${lines || 'no events'}` : 'nothing');
  return null;
}

let early: ReturnType<typeof deferred<AgentThreadEventsPage>>;
let after: ReturnType<typeof deferred<AgentThreadEventApi[]>>;
const signalOf = () => vi.mocked(listAgentThreadEvents).mock.calls[0][2]!;

beforeEach(() => {
  vi.useFakeTimers();
  drawn = [];
  early = deferred();
  after = deferred();
  const thread = { thread_id: ended.thread_id, jobs: [ended], messages: [] };
  vi.mocked(getAgentJob).mockReset().mockResolvedValue(ended);
  vi.mocked(getAgentJobThread)
    .mockReset()
    .mockResolvedValue(thread as unknown as AgentThreadApi);
  vi.mocked(listAgentThreadEvents).mockReset().mockReturnValue(early.promise);
  vi.mocked(listAllAgentThreadEvents).mockReset().mockReturnValue(after.promise);
  vi.mocked(streamAgentJob).mockReset().mockImplementation(stayOpen);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const open = () =>
  act(async () => {
    render(
      <AgentReadProvider userId="alice">
        <Page />
      </AgentReadProvider>,
    );
  });
const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

it('draws an ended turn with its events at once, and never without them', async () => {
  await open();
  expect(listAgentThreadEvents).toHaveBeenCalledOnce();
  expect(drawn).not.toContain('no events');
  await act(async () => early.resolve(pageOf(FIRST, SECOND)));
  expect(drawn.at(-1)).toBe('First,Second');
  expect(drawn).not.toContain('no events');
  // The read after the row is still out, and has nothing to add. It asks the server again.
  expect(page.loading).toBe(true);
  expect(listAllAgentThreadEvents).toHaveBeenCalledOnce();
  expect(vi.mocked(listAllAgentThreadEvents).mock.calls[0][1]?.first).toBeUndefined();
  await act(async () => after.resolve([FIRST, SECOND]));
  expect(page.loading).toBe(false);
  expect(drawn.at(-1)).toBe('First,Second');
});

it('adds what the turn stored between the two reads', async () => {
  await open();
  await act(async () => early.resolve(pageOf(FIRST)));
  expect(drawn.at(-1)).toBe('First');
  await act(async () => after.resolve([FIRST, SECOND]));
  expect(drawn.at(-1)).toBe('First,Second');
});

it('waits for them only so long, and then draws the conversation', async () => {
  await open();
  await pass(EVENTS_WAIT_MS - 1);
  expect(drawn.at(-1)).toBe('nothing');
  expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
  await pass(1);
  expect(drawn.at(-1)).toBe('no events');
  // The read after the row waits no longer either.
  expect(listAllAgentThreadEvents).toHaveBeenCalledOnce();
  await act(async () => early.resolve(pageOf(FIRST)));
  expect(drawn.at(-1)).toBe('First');
  await act(async () => after.resolve([FIRST, SECOND]));
  expect(drawn.at(-1)).toBe('First,Second');
});

it('finishes without them when they never come', async () => {
  await open();
  await pass(EVENTS_WAIT_MS);
  await act(async () => after.resolve([FIRST, SECOND]));
  expect(page.loading).toBe(false);
  expect(signalOf().aborted).toBe(true);
  // An older answer that still arrives changes nothing.
  const renders = drawn.length;
  await act(async () => early.resolve(pageOf(FIRST)));
  expect(drawn).toHaveLength(renders);
  expect(drawn.at(-1)).toBe('First,Second');
});

it('shows the first page of a long log when it comes, before the read after the row', async () => {
  await open();
  await pass(EVENTS_WAIT_MS);
  await act(async () => early.resolve(FULL));
  expect(drawn.at(-1)).toMatch(/^First,First/);
  expect(page.loading).toBe(true);
});

it('drops them once the read after the row has brought a page', async () => {
  await open();
  await pass(EVENTS_WAIT_MS);
  const [, options] = vi.mocked(listAllAgentThreadEvents).mock.calls[0];
  await act(async () => options?.onPage?.(FULL.events));
  expect(signalOf().aborted).toBe(true);
  // Read while the turn was shorter, it would count as the whole log and hold back later pages.
  await act(async () => early.resolve(pageOf(FIRST)));
  await act(async () => options?.onPage?.([{ ...SECOND, id: 1001 }]));
  expect(drawn.at(-1)).toMatch(/^First,First.*,Second$/);
});

it.each([403, 404])('takes the task away when the read after the row gets a %i', async (status) => {
  await open();
  await act(async () => early.resolve(pageOf(FIRST)));
  expect(drawn.at(-1)).toBe('First');
  await act(async () => after.reject(new APIError('refused', 'Refused', status)));
  expect(page.job).toBeNull();
  // A task that is not there has no message to retry.
  expect(page.error === null).toBe(status === 404);
});

it('keeps what it shows when the read after the row fails', async () => {
  await open();
  await act(async () => early.resolve(pageOf(FIRST)));
  await act(async () => after.reject(new APIError('failed', 'Failed', 500)));
  expect(drawn.at(-1)).toBe('First');
  expect(page.loading).toBe(false);
  expect(page.error).not.toBeNull();
});

it('goes on without them when they cannot be read', async () => {
  await open();
  await act(async () => early.reject(new Error('offline')));
  expect(drawn.at(-1)).toBe('no events');
  expect(page.error).toBeNull();
  await act(async () => after.resolve([FIRST]));
  expect(drawn.at(-1)).toBe('First');
  expect(page.error).toBeNull();
});

it('starts the read after the row with a page that more events follow', async () => {
  await open();
  await act(async () => early.resolve(FULL));
  // Not whole, so not shown as if it were: the read shows each page as it comes.
  expect(drawn.at(-1)).toBe('no events');
  const [, options] = vi.mocked(listAllAgentThreadEvents).mock.calls[0];
  expect(options?.after).toBe(0);
  expect(await options?.first).toBe(FULL);
});

it('drops them for a turn that is running, and does not wait', async () => {
  vi.mocked(getAgentJob).mockResolvedValue(liveTurn());
  await open();
  expect(signalOf().aborted).toBe(true);
  expect(drawn.at(-1)).toBe('no events');
  await act(async () => early.resolve(pageOf(FIRST)));
  expect(drawn.at(-1)).toBe('no events');
  await act(async () => after.resolve([FIRST]));
  expect(drawn.at(-1)).toBe('First');
});

it('stops reading them when the page is left', async () => {
  await open();
  expect(signalOf().aborted).toBe(false);
  cleanup();
  expect(signalOf().aborted).toBe(true);
});
