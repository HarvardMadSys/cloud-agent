import { describe, expect, it } from 'vitest';

import { isLiveRunState, runClock, runElapsed, runState, type RunStateJob } from './runState';

const running: RunStateJob = { state: 'running' };

describe('where a run stands', () => {
  it('follows a run from queued through its live stages', () => {
    expect(runState({ state: 'queued' })).toBe('queued');
    // A host took the turn and nothing is recorded yet, or the sandbox is being set up.
    expect(runState(running)).toBe('settingUp');
    expect(runState({ ...running, liveStage: 'setup' })).toBe('settingUp');
    // The sandbox is ready: the CLI starts, then the model's first response is awaited.
    expect(runState({ ...running, liveStage: 'agent', liveNote: 'Starting agent' })).toBe(
      'starting',
    );
    expect(
      runState({ ...running, liveStage: 'agent', liveNote: 'Waiting for first response' }),
    ).toBe('awaitingFirst');
    // The agent has started, with or without a note yet.
    expect(runState({ ...running, liveStage: 'agent' })).toBe('thinking');
    expect(runState({ ...running, liveStage: 'agent', liveNote: 'Waiting for LLM response' })).toBe(
      'thinking',
    );
    expect(runState({ ...running, liveStage: 'agent', liveNote: 'Receiving LLM response' })).toBe(
      'thinking',
    );
    expect(runState({ ...running, liveStage: 'agent', liveNote: 'Running tool call' })).toBe(
      'runningTool',
    );
  });

  it('is finishing, not done, once the agent has ended its turn and until the row says the run ended', () => {
    expect(runState({ ...running, liveStage: 'settled' })).toBe('finishing');
    expect(runState({ state: 'needs_review', liveStage: 'settled' })).toBe('done');
    expect(runState({ state: 'done' })).toBe('done');
  });

  it('says how a run ended, whatever its last records said', () => {
    expect(runState({ state: 'cancelled', liveNote: 'Running tool call' })).toBe('stopped');
    expect(runState({ state: 'failed', liveStage: 'agent' })).toBe('failed');
    expect(runState({ state: 'failed', cancelRequested: true }, true)).toBe('failed');
  });

  it('is stopping from the Stop request until the run has ended', () => {
    expect(runState({ ...running, liveNote: 'Running tool call' }, true)).toBe('stopping');
    expect(runState({ ...running, liveStage: 'settled', cancelRequested: true })).toBe('stopping');
    expect(runState({ state: 'queued', cancelRequested: true })).toBe('stopping');
    expect(runState({ state: 'cancelled', cancelRequested: true })).toBe('stopped');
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
    for (const state of ['done', 'stopped', 'failed'] as const) {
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
    // Stopped before it started: no time to give.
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
