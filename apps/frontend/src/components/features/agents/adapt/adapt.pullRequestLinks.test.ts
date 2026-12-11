// The pull request links a projected turn carries, kept apart from
// adapt.test.ts so that file stays within its size budget in
// eslint-test-ratchet.json.
//
// The page renders each of them as a link, so only a web address becomes
// one: a value in another scheme is no pull request at all.

import { describe, expect, it } from 'vitest';

import { toDisplayJob } from './jobAdapter';
import { RUNNING_JOB as JOB } from '@/test/agentJobs';

const PR = 'https://github.com/o/n/pull/44';

describe('pull request links', () => {
  it.each(['javascript:alert(1)', 'vscode://x', 'data:text/html,<p>', 'github.com/o/n/pull/44'])(
    'carries no pull request for %j',
    (url) => {
      const job = toDisplayJob(
        { ...JOB, state: 'succeeded', published_pr_url: url, workspace_pr_url: url },
        {},
      );

      expect(job.prUrl).toBeUndefined();
      expect(job.prLabel).toBeUndefined();
      expect(job.workspacePrUrl).toBeUndefined();
    },
  );

  it('carries a pull request on GitHub', () => {
    const job = toDisplayJob(
      { ...JOB, state: 'succeeded', published_pr_url: PR, workspace_pr_url: PR },
      {},
    );

    expect(job.prUrl).toBe(PR);
    expect(job.prLabel).toBe('draft PR 44');
    expect(job.workspacePrUrl).toBe(PR);
  });

  it('links the conversation’s newest pull request that is a web address', () => {
    const first = {
      ...JOB,
      thread_id: 'thread_1',
      state: 'succeeded' as const,
      published_pr_url: PR,
    };
    const second = { ...first, id: 'ajob_2', turn_no: 2, published_pr_url: 'javascript:alert(1)' };
    const thread = { thread_id: 'thread_1', jobs: [first, second], messages: [] };

    expect(toDisplayJob(first, { thread }).prUrl).toBe(PR);
    expect(toDisplayJob(second, { thread }).prUrl).toBe(PR);
  });
});
