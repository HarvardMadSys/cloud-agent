import { describe, expect, it } from 'vitest';

import { offersWatchPr, type WatchPrOfferInputs } from './watchPrOffer';

function inputs(overrides: Partial<WatchPrOfferInputs> = {}): WatchPrOfferInputs {
  return {
    userId: 'user-1',
    job: {
      id: 'job-1',
      state: 'done',
      prUrl: 'https://github.com/o/r/pull/1',
      workspacePrUrl: undefined,
      conversationState: 'idle',
    },
    isArchived: false,
    contextLost: false,
    submitting: null,
    mcp: { saving: false },
    ssh: { saving: false },
    watchPrAcceptedJobId: null,
    queue: {
      loaded: true,
      latestJobId: 'job-1',
      latestJobState: 'succeeded',
      messages: [],
      resuming: false,
    },
    ...overrides,
  };
}

const JOB = inputs().job;
const QUEUE = inputs().queue;

describe('offersWatchPr', () => {
  it("offers Watch PR on the owner's finished turn with a pull request and an idle queue", () => {
    expect(offersWatchPr(inputs())).toBe(true);
  });

  it("accepts the conversation's pull request, needs_review, and every finished queue state", () => {
    expect(
      offersWatchPr(
        inputs({
          job: { ...JOB, prUrl: undefined, workspacePrUrl: 'https://github.com/o/r/pull/2' },
        }),
      ),
    ).toBe(true);
    expect(offersWatchPr(inputs({ job: { ...JOB, state: 'needs_review' } }))).toBe(true);
    for (const latestJobState of ['failed', 'cancelled']) {
      expect(offersWatchPr(inputs({ queue: { ...QUEUE, latestJobState } }))).toBe(true);
    }
  });

  it('withholds it from a turn that is not ready for it', () => {
    const cases: Partial<WatchPrOfferInputs>[] = [
      { userId: undefined },
      { userId: '' },
      { job: { ...JOB, prUrl: undefined, workspacePrUrl: undefined } },
      { job: { ...JOB, state: 'failed' } },
      { job: { ...JOB, state: 'running' } },
      { isArchived: true },
      { contextLost: true },
    ];
    for (const overrides of cases) expect(offersWatchPr(inputs(overrides))).toBe(false);
  });

  it('withholds it while the composer sends or saves, or once this turn was accepted', () => {
    const cases: Partial<WatchPrOfferInputs>[] = [
      { submitting: 'draft' },
      { submitting: 'watchPr' },
      { mcp: { saving: true } },
      { ssh: { saving: true } },
      { watchPrAcceptedJobId: 'job-1' },
    ];
    for (const overrides of cases) expect(offersWatchPr(inputs(overrides))).toBe(false);
    expect(offersWatchPr(inputs({ watchPrAcceptedJobId: 'job-0' }))).toBe(true);
  });

  it('withholds it until the queue is known to have no other work', () => {
    const cases: Partial<WatchPrOfferInputs>[] = [
      { queue: { ...QUEUE, loaded: false } },
      { queue: { ...QUEUE, latestJobId: null } },
      { queue: { ...QUEUE, latestJobState: 'running' } },
      { queue: { ...QUEUE, latestJobState: null } },
      { queue: { ...QUEUE, messages: [{} as WatchPrOfferInputs['queue']['messages'][number]] } },
      { queue: { ...QUEUE, resuming: true } },
      { job: { ...JOB, conversationState: 'running' } },
      { job: { ...JOB, conversationState: 'queued' } },
    ];
    for (const overrides of cases) expect(offersWatchPr(inputs(overrides))).toBe(false);
  });
});
