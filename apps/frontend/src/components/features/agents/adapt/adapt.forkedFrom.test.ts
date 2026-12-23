// Where a copied conversation came from, as the thread read names it.

import { describe, expect, it } from 'vitest';

import { toDisplayJob } from './jobAdapter';
import { RUNNING_JOB as JOB, threadFields } from '@/test/agentJobs';

const job = { ...JOB, state: 'succeeded' as const };
const thread = { ...threadFields(JOB.thread_id), jobs: [job], messages: [] };

describe('the conversation a copy came from', () => {
  it('carries the source the thread read names, with the turn whose address opens it', () => {
    const copy = toDisplayJob(job, {
      thread: {
        ...thread,
        forked_from: { job_id: 'ajob_source', thread_id: 'athr_source', title: 'Original task' },
      },
    });

    expect(copy.forkedFrom).toEqual({ jobId: 'ajob_source', title: 'Original task' });
  });

  it.each([
    ['no thread read', undefined],
    ['a conversation that is no copy', { ...thread, forked_from: null }],
    ['a read from before the field', thread],
  ])('carries none for %s', (_case, read) => {
    expect(toDisplayJob(job, { thread: read })).not.toHaveProperty('forkedFrom');
  });
});
