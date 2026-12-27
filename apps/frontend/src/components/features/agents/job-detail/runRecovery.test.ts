import { describe, expect, it, vi } from 'vitest';

import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from '../adapt/jobAdapter';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import type { AgentJob } from '../types';
import {
  recoveryRequestId,
  resumeBlocker,
  retryBlocker,
  runRecovery,
  type RecoveryInputs,
} from './runRecovery';

function stopped(extra: Partial<AgentJob> = {}): AgentJob {
  return {
    ...toDisplayJob(
      { ...RUNNING_JOB, state: 'cancelled', conversation_state: 'idle', task_prompt: 'Fix it' },
      {},
    ),
    attempts: [{ no: 1, status: 'finished' }],
    sandboxId: 'asbx_1',
    workspaceShared: true,
    ...extra,
  };
}

function inputs(overrides: Partial<RecoveryInputs> = {}): RecoveryInputs {
  const job = stopped();
  return {
    job,
    submitting: null,
    saving: false,
    acceptedJobId: null,
    queue: { loaded: true, latestJobId: job.id, messages: [], resuming: false },
    modelUnavailable: false,
    ...overrides,
  };
}

describe('resumeBlocker and retryBlocker', () => {
  it('let the newest settled run send, whatever it ended as', () => {
    expect(resumeBlocker(inputs())).toBeNull();
    expect(retryBlocker(inputs())).toBeNull();
    for (const state of ['failed', 'done', 'needs_review'] as const) {
      expect(retryBlocker(inputs({ job: stopped({ state }) }))).toBeNull();
    }
  });

  it('wait while something runs or is being sent', () => {
    const QUEUE = inputs().queue;
    const cases: Partial<RecoveryInputs>[] = [
      { job: stopped({ state: 'running' }) },
      { job: stopped({ conversationState: 'running' }) },
      { submitting: 'draft' },
      { submitting: 'retry' },
      { saving: true },
      { queue: { ...QUEUE, resuming: true } },
      { queue: { ...QUEUE, loaded: false } },
      { acceptedJobId: stopped().id },
    ];
    for (const overrides of cases) {
      expect(resumeBlocker(inputs(overrides))).toBe('recovery.busy');
      expect(retryBlocker(inputs(overrides))).toBe('recovery.busy');
    }
  });

  it('say when the conversation has moved on or has messages waiting', () => {
    const QUEUE = inputs().queue;
    const later = inputs({ queue: { ...QUEUE, latestJobId: 'ajob_later' } });
    expect(resumeBlocker(later)).toBe('recovery.notLatest');
    const waiting = inputs({
      queue: { ...QUEUE, messages: [{ id: 'pm_1' } as RecoveryInputs['queue']['messages'][0]] },
    });
    expect(retryBlocker(waiting)).toBe('recovery.waiting');
    expect(resumeBlocker(inputs({ modelUnavailable: true }))).toBe('recovery.model');
  });

  it('send again only the owner’s own whole message, and never without its files', () => {
    const goalRound = stopped({ goalTurn: { round: 2 } });
    expect(retryBlocker(inputs({ job: goalRound }))).toBe('recovery.noMessage');
    expect(retryBlocker(inputs({ job: stopped({ threadPreview: true }) }))).toBe(
      'recovery.noMessage',
    );
    expect(retryBlocker(inputs({ job: stopped({ prompt: '  ' }) }))).toBe('recovery.noMessage');
    expect(retryBlocker(inputs({ job: stopped({ attachmentCount: 2 }) }))).toBe('recovery.files');
    expect(retryBlocker(inputs({ job: stopped() }))).toBeNull();
    expect(resumeBlocker(inputs({ job: stopped({ attachmentCount: 2 }) }))).toBeNull();
  });

  it('share one request key per action and conversation boundary', () => {
    expect(recoveryRequestId('retry', 'athr_1', 'ajob_2')).toBe('retry:v1:athr_1:ajob_2');
    expect(recoveryRequestId('resume', 'athr_1', 'ajob_2')).toBe('resume:v1:athr_1:ajob_2');
  });
});

describe('runRecovery', () => {
  const turns = [
    { jobId: 'ajob_first', displayNo: 1, state: 'done', forkable: true },
    { jobId: 'ajob_second', displayNo: 2, state: 'done', forkable: true },
  ] as ConversationTurnDescription[];

  function card(job: AgentJob, overrides: Partial<Parameters<typeof runRecovery>[0]> = {}) {
    return runRecovery({
      job,
      laterTurn: false,
      submitting: null,
      resume: { run: vi.fn(), blocked: null },
      retry: { run: vi.fn(), blocked: null },
      fork: { turns, anchorJobId: 'ajob_second', forkFrom: vi.fn() },
      ...overrides,
    });
  }

  it('offers Resume, Retry and a fork from the last run a fork can start from', () => {
    const forkFrom = vi.fn();
    const recovery = card(stopped(), {
      fork: { turns, anchorJobId: 'ajob_first', forkFrom },
    });
    expect(recovery?.resume).toMatchObject({ blocked: null, busy: false });
    expect(recovery?.retry).toMatchObject({ blocked: null, busy: false });
    expect(recovery?.fork?.runNumber).toBe(1);
    recovery?.fork?.onFork();
    expect(forkFrom).toHaveBeenCalledWith('ajob_first');
  });

  it('says which action is sending', () => {
    expect(card(stopped(), { submitting: 'retry' })?.retry?.busy).toBe(true);
    expect(card(stopped(), { submitting: 'retry' })?.resume?.busy).toBe(false);
    expect(card(stopped(), { submitting: 'resume' })?.resume?.busy).toBe(true);
  });

  it('offers on a failed run too', () => {
    expect(card(stopped({ state: 'failed' }))?.retry).toBeDefined();
  });

  it('leaves out what does not apply', () => {
    // Stopped before a host took it: nothing ran, so there is nothing to continue.
    expect(card(stopped({ attempts: [] }))?.resume).toBeUndefined();
    expect(card(stopped({ attempts: [] }))?.retry).toBeDefined();
    expect(card(stopped(), { retry: { run: vi.fn(), blocked: 'recovery.noMessage' } })).toEqual(
      expect.not.objectContaining({ retry: expect.anything() }),
    );
    // No earlier run to fork from, or no workspace a fork could share.
    expect(
      card(stopped(), {
        fork: { turns: [], anchorJobId: undefined, forkFrom: vi.fn() },
      })?.fork,
    ).toBeUndefined();
    expect(card(stopped({ sandboxId: undefined }))?.fork).toBeUndefined();
    expect(card(stopped({ workspaceShared: false }))?.fork).toBeUndefined();
  });

  it('offers the fork where that run’s Fork from here is offered', () => {
    const fork = (turn: Partial<ConversationTurnDescription>) =>
      card(stopped(), {
        fork: {
          turns: [{ ...turns[0], forkable: false, ...turn } as ConversationTurnDescription],
          anchorJobId: 'ajob_first',
          forkFrom: vi.fn(),
        },
      })?.fork;
    expect(fork({ forkUnavailable: 'running' })?.runNumber).toBe(1);
    expect(fork({ forkUnavailable: 'forking' })?.runNumber).toBe(1);
    expect(fork({ forkUnavailable: 'session' })).toBeUndefined();
    expect(fork({ forkUnavailable: 'running', state: 'failed' })).toBeUndefined();
  });

  it('offers Retry where the vendor may accept the same sign-in a moment later', () => {
    const refused = (next: string) =>
      card(
        stopped({
          state: 'failed',
          failureCause: 'subscription_sign_in_required',
          stateNote:
            'Claude did not accept the sign-in that Claude Code uses in this chat. Claude Code ' +
            `says: “401” ${next} (subscription_sign_in_required)`,
        }),
      );
    expect(refused('Send your message again.')?.retry).toBeDefined();
    expect(refused("Open this chat's Terminal tab.")).toBeUndefined();
  });

  it('offers nothing where another way on applies, or none does', () => {
    const none: AgentJob[] = [
      stopped({ state: 'done' }),
      stopped({ state: 'running' }),
      stopped({ archivedAt: '2026-12-01T00:00:00Z' }),
      stopped({ nativeState: 'lost' }),
      stopped({ goalTurn: { round: 1 } }),
      stopped({ state: 'failed', failureCause: 'repository_too_large' }),
      stopped({ state: 'failed', failureCause: 'site_misconfigured' }),
      stopped({ state: 'failed', failureCause: 'subscription_sign_in_required' }),
    ];
    for (const job of none) expect(card(job)).toBeUndefined();
    expect(card(stopped(), { laterTurn: true })).toBeUndefined();
  });
});
