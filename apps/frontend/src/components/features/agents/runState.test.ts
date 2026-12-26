import { describe, expect, it } from 'vitest';

import { isLiveRunState, runClock, runElapsed, runState, type RunStateJob } from './runState';

type Turn = Pick<RunStateJob, 'state'> & Partial<RunStateJob>;

/** The turn is its conversation's only one. */
function latestState(job: Turn, stopping = false) {
  const conversationState =
    job.state === 'queued' || job.state === 'running' || job.state === 'failed'
      ? job.state
      : 'idle';
  return runState({ conversationState, ...job }, { latest: true, stopping });
}

const running = { state: 'running' } as const;

describe('where a run stands', () => {
  it('follows a run from queued through its live stages', () => {
    expect(latestState({ state: 'queued' })).toBe('queued');
    // A host took the turn and nothing is recorded yet, or the sandbox is being set up.
    expect(latestState(running)).toBe('settingUp');
    expect(latestState({ ...running, liveStage: 'setup' })).toBe('settingUp');
    expect(latestState({ ...running, liveStage: 'agent', liveNote: 'Starting agent' })).toBe(
      'starting',
    );
    expect(
      latestState({ ...running, liveStage: 'agent', liveNote: 'Waiting for first response' }),
    ).toBe('awaitingFirst');
    expect(latestState({ ...running, liveStage: 'agent' })).toBe('thinking');
    expect(
      latestState({ ...running, liveStage: 'agent', liveNote: 'Waiting for LLM response' }),
    ).toBe('thinking');
    expect(
      latestState({ ...running, liveStage: 'agent', liveNote: 'Receiving LLM response' }),
    ).toBe('thinking');
    expect(latestState({ ...running, liveStage: 'agent', liveNote: 'Running tool call' })).toBe(
      'runningTool',
    );
  });

  it('is finishing, not done, once the agent has ended its turn and until the row says the run ended', () => {
    expect(latestState({ ...running, liveStage: 'settled' })).toBe('finishing');
    expect(latestState({ state: 'needs_review', liveStage: 'settled' })).toBe('done');
    expect(latestState({ state: 'done' })).toBe('done');
  });

  it('says how a run ended, whatever its last records said', () => {
    expect(latestState({ state: 'cancelled', liveNote: 'Running tool call' })).toBe('stopped');
    expect(latestState({ state: 'failed', liveStage: 'agent' })).toBe('failed');
    expect(latestState({ state: 'failed', cancelRequested: true }, true)).toBe('failed');
  });

  it('waits for the owner’s sign-in while the conversation’s latest turn failed for want of it', () => {
    const signIn = {
      state: 'failed',
      conversationState: 'failed',
      failureCause: 'subscription_sign_in_required',
    } as const;
    expect(runState(signIn, { latest: true })).toBe('signIn');
    expect(runState(signIn, { latest: true, stopping: true })).toBe('signIn');
    expect(runState({ ...signIn, failureCause: 'site_misconfigured' }, { latest: true })).toBe(
      'failed',
    );
    // Once a later turn has started, the conversation's state is that turn's; the failure cause is
    // still this one's.
    expect(runState({ ...signIn, conversationState: 'running' }, { latest: true })).toBe('failed');
    expect(runState({ ...signIn, conversationState: 'idle' }, { latest: true })).toBe('failed');
    expect(runState(signIn, { latest: false })).toBe('failed');
  });

  it('waits for the owner’s sign-in while the running turn does, until it is stopped or ends', () => {
    const waiting = { ...running, signInWait: true, liveStage: 'agent' } as const;
    expect(latestState(waiting)).toBe('signInWait');
    expect(isLiveRunState('signInWait')).toBe(true);
    expect(latestState(waiting, true)).toBe('stopping');
    expect(latestState({ ...waiting, state: 'failed' })).toBe('failed');
    expect(latestState({ ...waiting, state: 'cancelled' })).toBe('stopped');
  });

  it('waits for the owner’s answer while the run asks, until it is stopped or finishing', () => {
    const asking = { latest: true, asking: true };
    const tool = {
      ...running,
      conversationState: 'running',
      liveStage: 'agent',
      liveNote: 'Running tool call',
    } as const;
    expect(runState(tool, asking)).toBe('answerWait');
    expect(isLiveRunState('answerWait')).toBe(true);
    expect(runState(tool, { ...asking, stopping: true })).toBe('stopping');
    expect(runState({ ...tool, liveStage: 'settled' }, asking)).toBe('finishing');
    expect(runState({ ...tool, state: 'cancelled' }, asking)).toBe('stopped');
  });

  it('is stopping from the Stop request until the run has ended', () => {
    expect(latestState({ ...running, liveNote: 'Running tool call' }, true)).toBe('stopping');
    expect(latestState({ ...running, liveStage: 'settled', cancelRequested: true })).toBe(
      'stopping',
    );
    expect(latestState({ state: 'queued', cancelRequested: true })).toBe('stopping');
    expect(latestState({ state: 'cancelled', cancelRequested: true })).toBe('stopped');
  });

  it('is live until it has ended', () => {
    for (const state of [
      'queued',
      'settingUp',
      'starting',
      'awaitingFirst',
      'thinking',
      'runningTool',
      'finishing',
      'stopping',
    ] as const) {
      expect(isLiveRunState(state)).toBe(true);
    }
    for (const state of ['done', 'stopped', 'signIn', 'failed'] as const) {
      expect(isLiveRunState(state)).toBe(false);
    }
  });
});

describe('how long a run has taken', () => {
  const now = Date.parse('2026-12-21T12:10:00Z');
  const observedAt = Date.parse('2026-12-21T12:09:50Z');

  it('counts a queued run from when it was sent, and a live one from when it started', () => {
    const job = { createdAt: '2026-12-21T12:08:00Z', startedAt: '2026-12-21T12:09:00Z' };
    expect(runElapsed(job, 'queued', now, observedAt)).toBe(120_000);
    expect(runElapsed(job, 'finishing', now, observedAt)).toBe(60_000);
    // A row with no start counts from when the page first saw the run.
    expect(runElapsed({}, 'thinking', now, observedAt)).toBe(10_000);
    expect(runElapsed({ startedAt: '2026-12-21T12:11:00Z' }, 'thinking', now, observedAt)).toBe(0);
  });

  it('times an ended run from its start to its end, or by its attempt’s time', () => {
    const job = {
      startedAt: '2026-12-21T12:00:00Z',
      finishedAt: '2026-12-21T12:02:03Z',
      durationMs: 90_000,
    };
    expect(runElapsed(job, 'done', now, observedAt)).toBe(123_000);
    expect(runElapsed({ durationMs: 90_000 }, 'stopped', now, observedAt)).toBe(90_000);
    expect(runElapsed({ createdAt: '2026-12-21T12:00:00Z' }, 'stopped', now, observedAt)).toBe(
      undefined,
    );
  });

  it('writes the time in whole seconds', () => {
    expect(runClock(0)).toBe('0s');
    expect(runClock(45_900)).toBe('45s');
    expect(runClock(123_000)).toBe('2m 3s');
    expect(runClock(3_725_000)).toBe('1h 2m');
  });
});
