import { describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { jobRow } from '@/test/agentJobs';

import { elapsedLabel, runFacts } from './runFacts';
import type { AgentJob } from '../types';

/** Says the key it is given, so a test names what the panel would say. */
const t: Translator = (key) => key;

const TOO_LARGE =
  "source checkout (1.2 GiB including its Git objects) exceeds this host's 1 GiB retained import size limit";

const failedRow = (fields: Partial<AgentJobApi>) =>
  jobRow({ state: 'failed', task_prompt: 'Add checkout', ...fields });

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
      restart: null,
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
      modelConnectionId: 'mc_1',
    });

    expect(runFacts(null, loaded, t)).toEqual({
      turnFallback: loaded,
      state: 'failed',
      startedAt: '2026-08-20T09:00:00.000Z',
      finishedAt: '2026-08-20T09:05:00.000Z',
      openUrl: 'https://github.com/acme/widgets/pull/9',
      failureNote: 'The sandbox failed while running this response.',
      guidance: null,
      restart: {
        repo: 'acme/widgets',
        task_prompt: 'Add checkout',
        runtime: 'claude-code',
        model: 'qwen-test',
        model_connection_id: 'mc_1',
      },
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
        restart: null,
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
      const failed = failedRow({ detail: 'agent reported an error: quota exceeded' });
      expect(runFacts(failed, null, t).failureNote).toBe('quota exceeded');
      const stopped = jobRow({ state: 'cancelled', detail: 'cancelled by owner' });
      expect(runFacts(stopped, null, t).failureNote).toBe(
        'This response was stopped at your request.',
      );
    });

    it('says a failed row recorded no reason, and a stopped one says nothing', () => {
      expect(runFacts(failedRow({}), null, t).failureNote).toBe('runDetails.failureMissing');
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
      expect(runFacts(failedRow({ native_state: 'lost' }), null, t).guidance).toBe(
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
      expect(runFacts(failedRow({ native_state: 'ready' }), loaded, t).guidance).toBeNull();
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
      ['agent reported an error: quota exceeded', undefined, null],
      [null, undefined, null],
    ] as const)('tells a turn that failed with %j (cause %j) %s', (detail, cause, key) => {
      const facts = cause
        ? runFacts(null, loadedTurn({ state: 'failed', failureCause: cause }), t)
        : runFacts(failedRow({ detail }), null, t);
      expect(facts.guidance).toBe(key);
    });

    it('says nothing of a turn that did not fail', () => {
      for (const state of ['queued', 'running', 'succeeded', 'cancelled'] as const) {
        expect(runFacts(jobRow({ state }), null, t).guidance).toBeNull();
      }
    });
  });

  describe('restart', () => {
    const failed = {
      repo: 'acme/widgets',
      task_prompt: 'Add',
      runtime: 'codex',
      model: 'm',
      model_connection_id: 'mc_1',
    } as const;
    const restartOf = (row: Partial<AgentJobApi>) =>
      runFacts(failedRow({ ...failed, ...row }), null, t).restart;

    it('sends a failed turn again with its agent, connection, branch and skills', () => {
      const skills = [{ id: 7, name: 'review', description: '', revision: 2 }];
      expect(
        restartOf({
          task_prompt: '  Add  ',
          base_ref: 'release',
          reasoning_effort: 'high',
          skills,
        }),
      ).toEqual({
        repo: 'acme/widgets',
        task_prompt: 'Add',
        runtime: 'codex',
        model: 'm',
        model_connection_id: 'mc_1',
        reasoning_effort: 'high',
        base_ref: 'release',
        skill_ids: [7],
      });
      // Chosen without skills, it gets none, not the account's defaults.
      expect(restartOf({ skills: [] })).toMatchObject({ skill_ids: [] });
    });

    it('names a workspace without a repository, a project and an own plan as the server does', () => {
      expect(restartOf({ repo: null })).toMatchObject({ repo: null });
      const project = restartOf({ repo: null, project_id: 'proj_1', base_ref: 'main' });
      expect(project).toMatchObject({ project_id: 'proj_1' });
      expect(project).not.toHaveProperty('base_ref');
      expect(restartOf({ model_connection_id: 'sub_codex' })).toMatchObject({
        model_connection_id: 'sub_codex',
      });
    });

    it('offers no restart for a turn that did not fail', () => {
      for (const state of ['queued', 'running', 'succeeded', 'cancelled'] as const) {
        expect(restartOf({ state })).toBeNull();
      }
    });

    it('offers no restart where the turn cannot be sent again as it was', () => {
      expect(restartOf({ task_prompt: '   ' })).toBeNull();
      expect(restartOf({ model: '' })).toBeNull();
      expect(restartOf({ model_connection_id: null })).toBeNull();
      expect(restartOf({ thread_preview: true })).toBeNull();
      expect(restartOf({ turn_source: 'goal' })).toBeNull();
      const attachments = [{ id: 1, path: 'a.txt', size_bytes: 1, content_type: '' }];
      expect(restartOf({ attachments })).toBeNull();
      const source = { state: 'failed', modelConnectionId: 'mc_1' } as const;
      expect(runFacts(null, loadedTurn({ ...source, prompt: undefined }), t).restart).toBeNull();
      expect(runFacts(null, loadedTurn({ ...source, repo: '' }), t).restart).toBeNull();
    });
  });
});

describe('elapsedLabel', () => {
  it('says how long the turn ran', () => {
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', '2026-08-19T09:02:00.000Z', t)).toBe('2m');
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', '2026-08-19T09:00:00.000Z', t)).toBe('0ms');
    expect(elapsedLabel('2026-08-19T09:00:00.000Z', '2026-08-19T10:48:10.000Z', t)).toBe(
      '1h 48m 10s',
    );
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
