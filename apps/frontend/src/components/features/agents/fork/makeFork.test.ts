// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { forkAgentJob, type AgentForkApi } from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { APIError } from '@/lib/utils/errors';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { composerDraftStorageKey, updateStoredComposerDraft } from '../composer/useComposerDraft';
import { makeFork } from './makeFork';

vi.mock('@/lib/api/agents', () => ({ forkAgentJob: vi.fn() }));
// No wait before a lost request is sent again.
vi.mock('@/lib/api/reconnect', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/reconnect')>()),
  pause: async () => undefined,
}));

const CHILD = { id: 'child-turn', thread_id: 'child' } as AgentForkApi;
const LOST = new APIError('TIMEOUT_ERROR', 'HTTP 524: ', 524);
const rewind = (text: string) => makeFork('rewind', 'turn', 'owner', text);
const draft = () => {
  const raw = localStorage.getItem(composerDraftStorageKey('owner', 'child'));
  return raw && (JSON.parse(raw) as { value: string }).value;
};

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.clearAllMocks();
});

describe('a Fork asked for again before its answer', () => {
  it('is one Fork, whose task gets the latest message', async () => {
    vi.mocked(forkAgentJob).mockRejectedValueOnce(LOST).mockResolvedValue(CHILD);
    const first = rewind('old text');
    const second = rewind('new text');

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

describe('an answer that comes after the owner signed out', () => {
  it('leaves no draft in the browser', async () => {
    const held = deferred<AgentForkApi>();
    vi.mocked(forkAgentJob).mockReturnValue(held.promise);
    const made = rewind('the message');
    clearAccountResources();
    held.resolve(CHILD);
    await expect(made).resolves.toBe(CHILD);
    expect(draft()).toBeNull();
  });

  it('leaves the message of one who is back and asked again', async () => {
    const held = deferred<AgentForkApi>();
    vi.mocked(forkAgentJob).mockReturnValue(held.promise);
    const made = rewind('the message');
    clearAccountResources();
    void rewind('the message');
    held.resolve(CHILD);
    await made;
    expect(draft()).toBe('the message');
  });
});
