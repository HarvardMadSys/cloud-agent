import { afterEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { deferred } from '@/test/deferred';
import { JOIN_READ_MS, keptRead } from './keptRead';

const load = vi.fn<(signal: AbortSignal, part: string) => Promise<string>>();
const read = keptRead('kept-read-test', load);

afterEach(() => {
  vi.useRealTimers();
  load.mockReset();
});

/** Each call's answer, held. */
function heldAnswers() {
  const answers: ReturnType<typeof deferred<string>>[] = [];
  load.mockImplementation(() => {
    const answer = deferred<string>();
    answers.push(answer);
    return answer.promise;
  });
  return answers;
}

it('keeps the last answer for its account and arguments', async () => {
  load.mockResolvedValue('first');
  expect(read.last('alice', 'a')).toBeNull();
  await read.read('alice', 'a');
  expect(read.last('alice', 'a')).toBe('first');
  expect(read.last('alice', 'b')).toBeNull();
  expect(read.last('bob', 'a')).toBeNull();
  expect(read.last(undefined, 'a')).toBeNull();
  clearAccountResources();
  expect(read.last('alice', 'a')).toBeNull();
});

it('asks the server on every visit, and once for visits that overlap', async () => {
  const answers = heldAnswers();
  const both = [read.read('alice', 'a'), read.read('alice', 'a')];
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  answers[0].resolve('one');
  expect(await Promise.all(both)).toEqual(['one', 'one']);
  const next = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(2));
  answers[1].resolve('two');
  expect(await next).toBe('two');
});

it('keeps nothing without an account', async () => {
  load.mockResolvedValue('answer');
  expect(await read.read(undefined, 'a')).toBe('answer');
  expect(await read.reread(undefined, 'a')).toBe('answer');
  expect(load).toHaveBeenCalledTimes(2);
});

it('drops the read a change overtook, and gives its readers the newer answer', async () => {
  const answers = heldAnswers();
  const before = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  const after = read.reread('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(2));
  answers[0].resolve('from before');
  answers[1].resolve('changed');
  expect(await after).toBe('changed');
  expect(await before).toBe('changed');
  expect(read.last('alice', 'a')).toBe('changed');
  expect(load.mock.calls[0][0].aborted).toBe(true);
});

it('gives them the newer answer also where one was kept before', async () => {
  const answers = heldAnswers();
  read.keep('alice', 'kept', 'a');
  const before = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  const after = read.reread('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(2));
  answers[1].resolve('changed');
  expect(await after).toBe('changed');
  expect(await before).toBe('changed');
  expect(answers).toHaveLength(2);
});

it('shows nothing from before a change once reading what it left has failed', async () => {
  read.keep('alice', 'before the change', 'a');
  load.mockRejectedValueOnce(new Error('offline'));
  await expect(read.reread('alice', 'a')).rejects.toThrow('offline');
  expect(read.last('alice', 'a')).toBeNull();
  load.mockResolvedValue('changed');
  await read.read('alice', 'a');
  expect(read.last('alice', 'a')).toBe('changed');
});

it('forgets an answer, and sends again a read that may hold it', async () => {
  const answers = heldAnswers();
  read.keep('alice', 'before the change', 'a');
  const visit = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  read.forget('alice', 'a');
  expect(read.last('alice', 'a')).toBeNull();
  await vi.waitFor(() => expect(answers).toHaveLength(2));
  answers[0].resolve('before the change');
  answers[1].resolve('changed');
  expect(await visit).toBe('changed');
  expect(read.last('alice', 'a')).toBe('changed');
});

it('keeps a save’s answer over a read sent before it', async () => {
  const answers = heldAnswers();
  const before = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  read.keep('alice', 'saved', 'a');
  answers[0].resolve('from before');
  expect(await before).toBe('saved');
  expect(read.last('alice', 'a')).toBe('saved');
});

it('does not join a read that has gone unanswered for long', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  const answers = heldAnswers();
  void read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  vi.setSystemTime(Date.now() + JOIN_READ_MS + 1);
  const next = read.read('alice', 'a');
  await vi.waitFor(() => expect(answers).toHaveLength(2));
  answers[1].resolve('answered');
  expect(await next).toBe('answered');
});

it('never answers a read whose session has ended', async () => {
  const answers = heldAnswers();
  const settled = vi.fn();
  read.read('alice', 'a').then(settled, settled);
  await vi.waitFor(() => expect(answers).toHaveLength(1));
  clearAccountResources();
  answers[0].resolve('of the last session');
  await new Promise((resolve) => setTimeout(resolve));
  expect(settled).not.toHaveBeenCalled();
  expect(read.last('alice', 'a')).toBeNull();
});

it('reads ahead only what is not kept, and leaves a failure to the view', async () => {
  load.mockRejectedValueOnce(new Error('offline'));
  expect(await read.preload('alice', 'a')).toBeNull();
  load.mockResolvedValue('answer');
  expect(await read.preload('alice', 'a')).toBe('answer');
  expect(await read.preload('alice', 'a')).toBe('answer');
  expect(load).toHaveBeenCalledTimes(2);
  load.mockRejectedValueOnce(new Error('offline'));
  await expect(read.read('alice', 'a')).rejects.toThrow('offline');
  expect(read.last('alice', 'a')).toBe('answer');
});
