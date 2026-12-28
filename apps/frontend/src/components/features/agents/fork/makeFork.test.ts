// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { forkAgentJob, type AgentForkApi } from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { APIError } from '@/lib/utils/errors';
import { composerDraftStorageKey, updateStoredComposerDraft } from '../composer/useComposerDraft';
import { makeFork } from './makeFork';

vi.mock('@/lib/api/agents', () => ({ forkAgentJob: vi.fn() }));

const CHILD = { id: 'child-turn', thread_id: 'child' } as AgentForkApi;
const LOST = new APIError('TIMEOUT_ERROR', 'HTTP 524: ', 524);
const rewind = (text: string) => makeFork('rewind', 'turn', 'owner', text);
const draft = () => {
  const raw = localStorage.getItem(composerDraftStorageKey('owner', 'child'));
  return raw && (JSON.parse(raw) as { value: string }).value;
};

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('a Fork asked for again before its answer', () => {
  it('is one Fork, whose task gets the latest message', async () => {
    vi.mocked(forkAgentJob).mockRejectedValueOnce(LOST).mockResolvedValue(CHILD);
    const first = rewind('old text');
    await vi.advanceTimersByTimeAsync(0);
    const second = rewind('new text');
    await vi.advanceTimersByTimeAsync(5_000);

    expect(await Promise.all([first, second])).toEqual([CHILD, CHILD]);
    // The request whose answer was lost, and its one repeat.
    expect(forkAgentJob).toHaveBeenCalledTimes(2);
    expect(draft()).toBe('new text');
  });

  it('is a new one after an answer, also a refusal', async () => {
    const refused = new APIError('native_fork_failed', 'No room.', 409);
    vi.mocked(forkAgentJob).mockRejectedValueOnce(refused).mockResolvedValue(CHILD);
    await expect(rewind('text')).rejects.toBe(refused);
    await expect(rewind('text')).resolves.toBe(CHILD);
    expect(draft()).toBe('text');
  });
});

it.each(['typed since', ''])('leaves a draft the reader changed as it is: "%s"', async (typed) => {
  const held = deferred<AgentForkApi>();
  vi.mocked(forkAgentJob).mockReturnValue(held.promise);
  const made = rewind('the message');
  // The new task was in the list before the answer came, and its box was typed in, or sent.
  updateStoredComposerDraft('owner', 'child', () => typed);
  held.resolve(CHILD);
  await made;
  expect(draft()).toBe(typed);
});
