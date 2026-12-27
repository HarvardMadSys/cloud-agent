import { describe, expect, it } from 'vitest';

import { RUNNING_JOB as JOB } from '@/test/agentJobs';

import { toDisplayJob } from './jobAdapter';
import { failureCauseOf, ownerFailureMessage, signInRefusal } from './jobState';

/** The runner's SubscriptionSignInRequired, verbatim, as each kind of chat reads it. */
const DETAILS = [
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
    'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
    "lasts while this chat's sandbox runs. (subscription_sign_in_required)",
  "Grok Build is not signed in to Grok in this chat. Open this chat's Terminal tab, choose " +
    'Sign in to Grok, finish signing in there, and send your message again. Your other ' +
    'chats then start signed in too. (subscription_sign_in_required)',
];
/** The same for a login that its vendor did not accept. */
const REFUSED =
  'Claude did not accept the sign-in that Claude Code uses in this chat. Claude Code says: ' +
  '“Failed to authenticate. API Error: 401 “expired” token” Send your message again. If this ' +
  "goes on, open this chat's Terminal tab, choose Sign in to Claude, finish signing in there, " +
  "and send it once more. A sign-in lasts while this chat's sandbox runs. " +
  '(subscription_sign_in_required)';

describe('a turn that failed for want of a sign-in', () => {
  it.each(DETAILS)('is marked so, in the runner’s own words: %s', (detail) => {
    expect(ownerFailureMessage(detail)).toBe(detail);
    const job = toDisplayJob({ ...JOB, state: 'failed', detail }, {});
    expect(job.failureCause).toBe('subscription_sign_in_required');
    expect(job.stateNote).toBe(detail);
  });

  it('is told apart from one whose sign-in was not accepted, which quotes the agent', () => {
    expect(ownerFailureMessage(REFUSED)).toBe(REFUSED);
    expect(failureCauseOf(REFUSED)).toBe('subscription_sign_in_required');
    const said = 'Failed to authenticate. API Error: 401 “expired” token';
    expect(signInRefusal(REFUSED)).toEqual({ said, mayPass: true });
    const over = REFUSED.replace(
      ' Send your message again. If this goes on, open',
      ' Open',
    ).replace('and send it once more.', 'and send your message again.');
    expect(signInRefusal(over)).toEqual({ said, mayPass: false });
    for (const detail of [...DETAILS, 'agent exited 1', null]) {
      expect(signInRefusal(detail)).toBeNull();
    }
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
          { id: 1, path: 'data.csv', size_bytes: 12, content_type: 'text/csv' },
          { id: 2, path: 'notes/plan.md', size_bytes: 40, content_type: 'text/markdown' },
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
