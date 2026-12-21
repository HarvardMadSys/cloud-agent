import { describe, expect, it } from 'vitest';

import type { PendingMessageApi } from '@/lib/api/pendingMessages';
import { jobRow } from '@/test/agentJobs';
import type { AgentJob } from '../types';
import { codeReviewFixPrompt } from './codeReview';
import type { ConversationTurnDescription } from './conversationTurnNavigation';
import { liveTurnOf, sideChatBusy, sideChatReview, sideChatTurnState } from './sideChatState';

function job(fields: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'side-3',
    threadId: 'side',
    sandboxId: 'shared',
    state: 'done',
    conversationState: 'idle',
    prompt: 'Review the change',
    ...fields,
  } as AgentJob;
}
function turn(fields: Partial<ConversationTurnDescription>): ConversationTurnDescription {
  return { key: fields.jobId, isCurrent: false, ...fields } as ConversationTurnDescription;
}

describe('sideChatBusy', () => {
  it('is busy while a message is being submitted', () => {
    expect(sideChatBusy(true, false, 'ready')).toBe(true);
  });

  it('is busy while a side chat in view is being prepared', () => {
    expect(sideChatBusy(false, true, 'preparing')).toBe(true);
  });

  it('is not busy while preparing out of view, or once ready', () => {
    expect(sideChatBusy(false, false, 'preparing')).toBe(false);
    expect(sideChatBusy(false, true, 'ready')).toBe(false);
  });
});

describe('liveTurnOf', () => {
  const turns = [
    turn({ jobId: 'side-2', isCurrent: false }),
    turn({ jobId: 'side-3', isCurrent: true }),
  ];

  it('finds the running turn the pane shows', () => {
    expect(liveTurnOf(job({ state: 'running' }), turns)).toBe(turns[1]);
  });

  it('has none without a turn, or when the turn is not running', () => {
    expect(liveTurnOf(null, turns)).toBeUndefined();
    expect(liveTurnOf(job({ state: 'done' }), turns)).toBeUndefined();
  });

  it('has none when the running turn is not the current one of its row', () => {
    expect(
      liveTurnOf(job({ state: 'running' }), [turn({ jobId: 'side-3', isCurrent: false })]),
    ).toBeUndefined();
    expect(
      liveTurnOf(job({ state: 'running' }), [turn({ jobId: 'side-2', isCurrent: true })]),
    ).toBeUndefined();
  });
});

describe('sideChatTurnState', () => {
  const session = { threadId: 'side', sandboxId: 'shared', jobId: 'side-3' };
  const sourceJob = { sandboxId: 'shared' };
  const base = {
    session,
    job: job(),
    sourceJob,
    status: 'ready',
    loading: false,
    loadError: null,
  };

  it('shows the session turn it loaded, ready for a message', () => {
    expect(sideChatTurnState(base)).toEqual({
      belongsToSide: true,
      current: base.job,
      ready: true,
      running: false,
      unavailable: false,
    });
  });

  it('shows nothing without a session or a loaded job', () => {
    for (const state of [
      sideChatTurnState({ ...base, session: null }),
      sideChatTurnState({ ...base, job: null }),
    ]) {
      expect(state).toEqual({
        belongsToSide: false,
        current: null,
        ready: false,
        running: false,
        unavailable: false,
      });
    }
  });

  it('does not take a job from another conversation or sandbox as its own', () => {
    expect(sideChatTurnState({ ...base, job: job({ threadId: 'main' }) }).belongsToSide).toBe(
      false,
    );
    expect(sideChatTurnState({ ...base, job: job({ sandboxId: 'other' }) }).belongsToSide).toBe(
      false,
    );
    const moved = sideChatTurnState({
      ...base,
      session: { ...session, sandboxId: 'other' },
      job: job({ sandboxId: 'other' }),
    });
    expect(moved.belongsToSide).toBe(false);
    expect(moved.current).toBeNull();
  });

  it('shows no turn while the loaded job is another turn of its conversation', () => {
    const state = sideChatTurnState({ ...base, job: job({ id: 'side-2' }) });
    expect(state.belongsToSide).toBe(true);
    expect(state.current).toBeNull();
    expect(state.ready).toBe(false);
  });

  it('is not ready while preparing, loading or failing to load', () => {
    expect(sideChatTurnState({ ...base, status: 'preparing' }).ready).toBe(false);
    expect(sideChatTurnState({ ...base, loading: true }).ready).toBe(false);
    expect(sideChatTurnState({ ...base, loadError: 'Could not load' }).ready).toBe(false);
  });

  it('is running while its turn is queued or running', () => {
    expect(sideChatTurnState({ ...base, job: job({ state: 'running' }) }).running).toBe(true);
    expect(sideChatTurnState({ ...base, job: job({ state: 'queued' }) }).running).toBe(true);
  });

  it('is unavailable once archived or once its context is lost', () => {
    expect(
      sideChatTurnState({ ...base, job: job({ archivedAt: '2026-12-01T00:00:00Z' }) }).unavailable,
    ).toBe(true);
    expect(sideChatTurnState({ ...base, job: job({ nativeState: 'lost' }) }).unavailable).toBe(
      true,
    );
    expect(sideChatTurnState({ ...base, job: job({ contextStatus: 'lost' }) }).unavailable).toBe(
      true,
    );
    expect(sideChatTurnState({ ...base, job: job({ archivedAt: null }) }).unavailable).toBe(false);
  });
});

describe('sideChatReview', () => {
  const current = job();
  const base = {
    tab: { reviewPrompt: 'Review the change' },
    session: { reviewSent: true },
    current,
    turns: [{ jobId: 'side-2' }, { jobId: 'side-3' }],
    threadJobs: [jobRow({ id: 'side-2', turn_no: 2 }), jobRow({ id: 'side-3', turn_no: 3 })],
    ready: true,
    unavailable: false,
    submitting: false,
    queue: { messages: [] as PendingMessageApi[] },
  };

  it('offers a fix once the review it sent is its newest turn and succeeded', () => {
    expect(sideChatReview(base)).toEqual({ completedReview: true, canFixReview: true });
    expect(
      sideChatReview({ ...base, current: job({ state: 'needs_review' }) }).completedReview,
    ).toBe(true);
  });

  it('offers no fix unless the newest turn is the review it sent and it succeeded', () => {
    for (const review of [
      sideChatReview({ ...base, tab: {} }),
      sideChatReview({ ...base, session: null }),
      sideChatReview({ ...base, session: {} }),
      sideChatReview({ ...base, current: null }),
      sideChatReview({ ...base, current: job({ prompt: 'Something else' }) }),
      sideChatReview({ ...base, current: job({ state: 'failed' }) }),
      sideChatReview({ ...base, turns: [{ jobId: 'side-2' }] }),
      sideChatReview({
        ...base,
        threadJobs: [...base.threadJobs, jobRow({ id: 'side-4', turn_no: 4 })],
      }),
    ]) {
      expect(review).toEqual({ completedReview: false, canFixReview: false });
    }
  });

  it('keeps the fix button but cannot start a fix while the side chat cannot take one', () => {
    for (const review of [
      sideChatReview({ ...base, ready: false }),
      sideChatReview({ ...base, unavailable: true }),
      sideChatReview({ ...base, current: job({ conversationState: 'running' }) }),
      sideChatReview({ ...base, submitting: true }),
      sideChatReview({
        ...base,
        queue: { messages: [{ prompt: codeReviewFixPrompt } as PendingMessageApi] },
      }),
    ]) {
      expect(review).toEqual({ completedReview: true, canFixReview: false });
    }
  });

  it('can start a fix while other messages wait', () => {
    expect(
      sideChatReview({
        ...base,
        queue: { messages: [{ prompt: 'Another question' } as PendingMessageApi] },
      }).canFixReview,
    ).toBe(true);
  });
});
