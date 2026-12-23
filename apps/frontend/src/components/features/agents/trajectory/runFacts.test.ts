import { describe, expect, it } from 'vitest';

import type { Translator } from '@/lib/i18n/translate';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { jobRow } from '@/test/agentJobs';

import { elapsedLabel, runFacts } from './runFacts';
import type { AgentJob } from '../types';

/** Says the key it is given, so a test names what the panel would say. */
const t: Translator = (key) => key;

const TOO_LARGE =
  "source checkout (1.2 GiB including its Git objects) exceeds this host's 1 GiB retained import size limit";

/** The turn the page has loaded. */
function loadedTurn(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'ajob_1',
    threadId: 'athr_1',
    turnNo: 1,
    title: 'Add checkout',
    prompt: 'Add checkout',
    state: 'running',
    conversationState: 'running',
    repo: 'acme/widgets',
    baseSha: 'abcdef1',
    branch: 'agent/checkout',
    runtime: 'claude-code',
    model: 'qwen-test',
    attempts: [{ no: 1, status: 'live' }],
    events: [],
    diffFiles: [],
    ...overrides,
  };
}

describe('runFacts', () => {
  it('reads the turn from its row and nothing from the loaded turn beside it', () => {
    const row = jobRow({
      state: 'succeeded',
      started_at: '2026-08-19T09:00:00.000Z',
      finished_at: '2026-08-19T09:02:00.000Z',
      published_pr_url: 'https://github.com/acme/widgets/pull/7',
      repo: 'acme/widgets',
      task_prompt: '  Add checkout  ',
      model: 'gpt-observed',
    });
    const loaded = loadedTurn({
      state: 'failed',
      stateNote: 'The loaded turn failed.',
      startedAt: '2026-08-20T09:00:00.000Z',
      finishedAt: '2026-08-20T09:05:00.000Z',
      prUrl: 'https://github.com/acme/widgets/pull/9',
      nativeState: 'lost',
    });

    expect(runFacts(row, loaded, t)).toEqual({
      turnFallback: null,
      state: 'succeeded',
      startedAt: '2026-08-19T09:00:00.000Z',
      finishedAt: '2026-08-19T09:02:00.000Z',
      openUrl: 'https://github.com/acme/widgets/pull/7',
      failureNote: undefined,
      guidance: null,
      repo: 'acme/widgets',
      prompt: 'Add checkout',
      model: 'gpt-observed',
      restartable: false,
    });
  });

  it('stands the loaded turn in for a missing row', () => {
    const loaded = loadedTurn({
      state: 'failed',
      stateNote: 'The sandbox failed while running this response.',
      startedAt: '2026-08-20T09:00:00.000Z',
      finishedAt: '2026-08-20T09:05:00.000Z',
      prUrl: 'https://github.com/acme/widgets/pull/9',
      prompt: ' Add checkout ',
    });

    expect(runFacts(null, loaded, t)).toEqual({
      turnFallback: loaded,
      state: 'failed',
      startedAt: '2026-08-20T09:00:00.000Z',
      finishedAt: '2026-08-20T09:05:00.000Z',
      openUrl: 'https://github.com/acme/widgets/pull/9',
      failureNote: 'The sandbox failed while running this response.',
      guidance: 'runDetails.followUp',
      repo: 'acme/widgets',
      prompt: 'Add checkout',
      model: 'qwen-test',
      restartable: true,
    });
  });

  it('says nothing it does not know without a row or a loaded turn', () => {
    for (const job of [null, undefined]) {
      expect(runFacts(job, null, t)).toEqual({
        turnFallback: null,
        state: null,
        startedAt: null,
        finishedAt: null,
        openUrl: undefined,
        failureNote: undefined,
        guidance: null,
        repo: undefined,
        prompt: '',
        model: undefined,
        restartable: false,
      });
    }
  });

  it('gives a loaded turn its row state', () => {
    for (const [loaded, row] of [
      ['queued', 'queued'],
      ['running', 'running'],
      ['done', 'succeeded'],
      ['needs_review', 'succeeded'],
      ['failed', 'failed'],
      ['cancelled', 'cancelled'],
    ] as const) {
      expect.soft(runFacts(null, loadedTurn({ state: loaded }), t).state, loaded).toBe(row);
    }
  });

  it('takes a time missing from the row as not recorded, even when the loaded turn has one', () => {
    const loaded = loadedTurn({ startedAt: '2026-08-20T09:00:00.000Z' });
    const facts = runFacts(jobRow({ state: 'running' }), loaded, t);
    expect(facts.startedAt).toBeNull();
    expect(facts.finishedAt).toBeNull();
    expect(runFacts(null, loadedTurn(), t).startedAt).toBeNull();
  });

  it('links a pull request only when it is a web address', () => {
    const linked = (url: string | null) =>
      runFacts(jobRow({ state: 'succeeded', published_pr_url: url }), null, t).openUrl;
    expect(linked('http://git.example/acme/widgets/pull/7')).toBe(
      'http://git.example/acme/widgets/pull/7',
    );
    expect(linked('javascript:alert(1)')).toBeUndefined();
    expect(linked('pull/7')).toBeUndefined();
    expect(linked(null)).toBeUndefined();
    expect(runFacts(null, loadedTurn({ prUrl: 'ftp://acme/7' }), t).openUrl).toBeUndefined();
  });

  describe('failure note', () => {
    it("says why a failed or stopped row ended in its owner's words", () => {
      const failed = jobRow({ state: 'failed', detail: 'agent reported an error: quota exceeded' });
      expect(runFacts(failed, null, t).failureNote).toBe('quota exceeded');
      const stopped = jobRow({ state: 'cancelled', detail: 'cancelled by owner' });
      expect(runFacts(stopped, null, t).failureNote).toBe(
        'This response was stopped at your request.',
      );
    });

    it('says a failed row recorded no reason, and a stopped one says nothing', () => {
      expect(runFacts(jobRow({ state: 'failed' }), null, t).failureNote).toBe(
        'runDetails.failureMissing',
      );
      expect(runFacts(jobRow({ state: 'cancelled' }), null, t).failureNote).toBeUndefined();
    });

    it("uses the loaded turn's own note in place of a missing row", () => {
      expect(runFacts(null, loadedTurn({ state: 'failed' }), t).failureNote).toBe(
        'The run stopped before it could finish. No failure details were recorded.',
      );
      const stopped = loadedTurn({ state: 'cancelled', stateNote: 'Stopped by you.' });
      expect(runFacts(null, stopped, t).failureNote).toBe('Stopped by you.');
      expect(runFacts(null, loadedTurn({ state: 'cancelled' }), t).failureNote).toBeUndefined();
    });

    it('says nothing for a turn that neither failed nor stopped', () => {
      for (const state of ['queued', 'running', 'succeeded'] as const) {
        const row = jobRow({ state, detail: 'agent reported an error: quota exceeded' });
        expect(runFacts(row, null, t).failureNote).toBeUndefined();
      }
    });
  });

  describe('guidance', () => {
    it('explains a lost context first, whatever the state', () => {
      expect(runFacts(jobRow({ state: 'failed', native_state: 'lost' }), null, t).guidance).toBe(
        'runDetails.contextLost',
      );
      expect(
        runFacts(jobRow({ state: 'succeeded', context_status: 'lost' }), null, t).guidance,
      ).toBe('runDetails.contextLost');
      expect(runFacts(null, loadedTurn({ state: 'done', nativeState: 'lost' }), t).guidance).toBe(
        'runDetails.contextLost',
      );
      expect(
        runFacts(null, loadedTurn({ state: 'cancelled', contextStatus: 'lost' }), t).guidance,
      ).toBe('runDetails.contextLost');
    });

    it('reads a lost context from the row alone when there is one', () => {
      const loaded = loadedTurn({ state: 'failed', nativeState: 'lost' });
      expect(runFacts(jobRow({ state: 'failed', native_state: 'ready' }), loaded, t).guidance).toBe(
        'runDetails.followUp',
      );
    });

    it.each([
      [TOO_LARGE, undefined, 'runDetails.repositoryLimit'],
      [null, 'repository_too_large', 'runDetails.repositoryLimit'],
      [
        'Site misconfigured: this server has no MCP relay',
        undefined,
        'runDetails.siteMisconfigured',
      ],
      [
        'site misconfigured: this server has no MCP relay',
        undefined,
        'runDetails.siteMisconfigured',
      ],
      [null, 'site_misconfigured', 'runDetails.siteMisconfigured'],
      [
        'Claude Code is not signed in (subscription_sign_in_required)',
        undefined,
        'runDetails.signInRequired',
      ],
      [null, 'subscription_sign_in_required', 'runDetails.signInRequired'],
      ['agent reported an error: quota exceeded', undefined, 'runDetails.followUp'],
      [null, undefined, 'runDetails.followUp'],
    ] as const)('tells a turn that failed with %j (cause %j) %s', (detail, cause, key) => {
      const facts = cause
        ? runFacts(null, loadedTurn({ state: 'failed', failureCause: cause }), t)
        : runFacts(jobRow({ state: 'failed', detail }), null, t);
      expect(facts.guidance).toBe(key);
    });

    it('asks for a follow-up after a stop, and says nothing otherwise', () => {
      expect(runFacts(jobRow({ state: 'cancelled' }), null, t).guidance).toBe(
        'runDetails.stoppedFollowUp',
      );
      for (const state of ['queued', 'running', 'succeeded'] as const) {
        expect(runFacts(jobRow({ state }), null, t).guidance).toBeNull();
      }
    });
  });

  describe('restart', () => {
    const failed = {
      state: 'failed',
      repo: 'acme/widgets',
      task_prompt: 'Add',
      model: 'm',
    } as const;

    it('restarts a failed turn with its project key, trimmed prompt and model', () => {
      const facts = runFacts(jobRow({ ...failed, repo: null, task_prompt: '  Add  ' }), null, t);
      expect(facts).toMatchObject({
        repo: TEMPORARY_WORKSPACE,
        prompt: 'Add',
        model: 'm',
        restartable: true,
      });
    });

    it('offers no restart for a turn that did not fail', () => {
      for (const state of ['queued', 'running', 'succeeded', 'cancelled'] as const) {
        expect(runFacts(jobRow({ ...failed, state }), null, t).restartable).toBe(false);
      }
    });

    it('offers no restart without a prompt or a model to send again', () => {
      expect(runFacts(jobRow({ ...failed, task_prompt: '   ' }), null, t).restartable).toBe(false);
      expect(runFacts(jobRow({ ...failed, model: '' }), null, t).restartable).toBe(false);
      const unprompted = loadedTurn({ state: 'failed', prompt: undefined });
      expect(runFacts(null, unprompted, t)).toMatchObject({ prompt: '', restartable: false });
      const unnamed = loadedTurn({ state: 'failed', repo: '' });
      expect(runFacts(null, unnamed, t)).toMatchObject({ repo: '', restartable: false });
    });
  });
});

describe('elapsedLabel', () => {
  it('says how long the turn ran', () => {
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', '2026-08-19T09:02:00.000Z', t)).toBe('2m');
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', '2026-08-19T09:00:00.000Z', t)).toBe('0ms');
  });

  it('says the time was not recorded without both ends in order', () => {
    const notRecorded = 'stepDetails.notRecorded';
    expect(elapsedLabel(null, '2026-08-19T09:02:00.000Z', t)).toBe(notRecorded);
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', null, t)).toBe(notRecorded);
    expect(elapsedLabel('not a time', '2026-08-19T09:02:00.000Z', t)).toBe(notRecorded);
    expect(elapsedLabel('2026-08-19T09:02:00.000Z', '2026-08-19T09:00:00.000Z', t)).toBe(
      notRecorded,
    );
  });
});
