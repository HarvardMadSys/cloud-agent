import { describe, expect, it } from 'vitest';

import { RUNNING_JOB as JOB } from '@/test/agentJobs';

import { lifecyclePhaseLabel, toDisplayEvent } from './events';
import { toDisplayJob } from './jobAdapter';
import { ownerFailureMessage } from './jobState';

describe('a script of the environment that failed', () => {
  it('says which script of the environment failed, over its output as written', () => {
    // Words of the platform's own failures, and a name with an underscore.
    const output =
      'node_modules missing\nlease expired; superseded (subscription_sign_in_required)';
    const detail = `Environment start failed (3): ${output}`;
    const expected = `The environment’s start script failed with exit code 3.\n${output}`;
    const error = {
      id: 1,
      attempt_id: 1,
      seq: 1,
      event_type: 'error',
      payload: { text: detail },
      created_at: null,
    };
    expect(ownerFailureMessage(detail)).toBe(expected);
    expect(toDisplayEvent(error)).toEqual({
      kind: 'lifecycle',
      text: expected,
      sourceEventId: 1,
    });
    expect(lifecyclePhaseLabel(expected)).toEqual({ text: expected, milestone: false });
    const shown = toDisplayJob({ ...JOB, state: 'failed', detail }, {});
    expect(shown.stateNote).toBe(expected);
    expect(shown.failureCause).toBeUndefined();
  });

  it('never reads a cause out of what a setup script wrote', () => {
    const detail =
      "setup failed (1): source archive exceeds this host's 1.00 GiB retained import size limit";
    expect(ownerFailureMessage(detail)).toBe(detail);
    expect(toDisplayJob({ ...JOB, state: 'failed', detail }, {}).failureCause).toBeUndefined();
  });
});
