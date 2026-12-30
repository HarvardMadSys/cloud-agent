import { describe, expect, it } from 'vitest';

import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { RUNNING_JOB as JOB } from '@/test/agentJobs';
import { attemptLog, text } from '@/test/trajectories';
import { gitStatus } from '@/test/workspace';

import { createDisplayJobAdapter } from './jobAdapter';

describe('projecting a running turn again', () => {
  it('keeps the changed paths of one status read while the turn streams', () => {
    const project = createDisplayJobAdapter();
    const streamed = withRead(NO_TRAJECTORY, [attemptLog([text('Streamed.')])]);
    const gitMetadata = gitStatus({
      revision: 'a'.repeat(64),
      branch: 'agent/work',
      changes: [{ code: ' M', path: 'src/app.ts' }],
    });
    const pending = project(JOB, { gitMetadataPending: true });
    const stillPending = project(JOB, {
      trajectory: streamed,
      gitMetadataPending: true,
    });
    expect(stillPending.diffFiles).toEqual([]);
    expect(stillPending.diffFiles).toBe(pending.diffFiles);

    const first = project(JOB, { gitMetadata });
    const again = project(JOB, {
      trajectory: streamed,
      gitMetadata,
    });
    expect(again.diffFiles).toEqual(['src/app.ts']);
    expect(again.diffFiles).toBe(first.diffFiles);
    const reread = project(JOB, {
      gitMetadata: {
        ...gitMetadata,
        changes: [...gitMetadata.changes, { code: '??', path: 'src/new.ts' }],
        change_count: 2,
      },
    });
    expect(reread.diffFiles).toEqual(['src/app.ts', 'src/new.ts']);
  });
});
