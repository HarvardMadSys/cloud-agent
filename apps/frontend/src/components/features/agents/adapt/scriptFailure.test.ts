import { describe, expect, it } from 'vitest';

import { RUNNING_JOB as JOB } from '@/test/agentJobs';
import { attemptLog, happened } from '@/test/trajectories';

import { lifecyclePhaseLabel } from './events';
import { toDisplayJob } from './jobAdapter';
import { ownerFailureMessage } from './jobState';
import { turnRows } from './turnRows';

describe('a script of the environment that failed', () => {
  it('says which script of the environment failed, over its output as written', () => {
    // Words of the platform's own failures, and a name with an underscore.
    const output =
      'node_modules missing\nlease expired; superseded (subscription_sign_in_required)';
    const detail = `Environment start failed (3): ${output}`;
    const expected = `The environment’s start script failed with exit code 3.\n${output}`;
    expect(ownerFailureMessage(detail)).toBe(expected);
    const failed = attemptLog([happened('error', {}, { state: 'failed', output: detail })]);
    expect(turnRows([failed])).toMatchObject([{ kind: 'lifecycle', text: expected }]);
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
