import { describe, expect, it } from 'vitest';

import { RUNNING_JOB as JOB } from '@/test/agentJobs';

import { toDisplayJob } from './jobAdapter';
import { failureCauseOf, ownerFailureMessage } from './jobState';

// A turn that found its agent not signed in to the owner's own subscription:
// the page reads the runner's reason, and how many files the turn's message
// carried, to offer the sign-in and say what then becomes of the message.

/** The runner's SubscriptionSignInRequired, verbatim, as each kind of chat reads it. */
const DETAILS = [
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
    'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
    "lasts while this chat's sandbox runs. (subscription_sign_in_required)",
  "Grok Build is not signed in to Grok in this chat. Open this chat's Terminal tab, choose " +
    'Sign in to Grok, finish signing in there, and send your message again. Your other ' +
    'chats then start signed in too. (subscription_sign_in_required)',
];

describe('a turn that failed for want of a sign-in', () => {
  it.each(DETAILS)('is marked so, in the runner’s own words: %s', (detail) => {
    expect(ownerFailureMessage(detail)).toBe(detail);
    const job = toDisplayJob({ ...JOB, state: 'failed', detail }, {});
    expect(job.failureCause).toBe('subscription_sign_in_required');
    expect(job.stateNote).toBe(detail);
  });

  it('is told apart from a failure that only mentions signing in', () => {
    expect(failureCauseOf('agent reported an error: please sign in again')).toBeUndefined();
    expect(failureCauseOf(null)).toBeUndefined();
  });

  it('counts the files its message carried', () => {
    const attached = toDisplayJob(
      {
        ...JOB,
        attachments: [
          { id: 1, path: 'data.csv', size_bytes: 12 },
          { id: 2, path: 'notes/plan.md', content_type: 'text/markdown', size_bytes: 40 },
        ],
      },
      {},
    );
    expect(attached.attachmentCount).toBe(2);
    // The files themselves, for the chips over the prompt.
    expect(attached.attachments).toEqual([
      { path: 'data.csv', sizeBytes: 12 },
      { path: 'notes/plan.md', sizeBytes: 40 },
    ]);
    expect(toDisplayJob({ ...JOB, attachments: [] }, {}).attachmentCount).toBeUndefined();
    expect(toDisplayJob({ ...JOB, attachments: [] }, {}).attachments).toBeUndefined();
    expect(toDisplayJob(JOB, {}).attachmentCount).toBeUndefined();
  });

  it('knows a transcript page’s bounded copy of the turn, which may lack both', () => {
    expect(toDisplayJob({ ...JOB, thread_preview: true }, {}).threadPreview).toBe(true);
    expect(toDisplayJob({ ...JOB, thread_preview: false }, {}).threadPreview).toBeUndefined();
    expect(toDisplayJob(JOB, {}).threadPreview).toBeUndefined();
  });
});
