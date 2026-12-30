import { describe, expect, it } from 'vitest';

import { gitStatus } from '@/test/workspace';
import { changedFileCount, knownChangeCount } from '../conversationJob';
import { workspaceGitProjection } from './workspaceGit';

describe('workspace Git metadata projection', () => {
  it('projects distinct changed paths without claiming a parsed diff', () => {
    expect(
      workspaceGitProjection({
        gitMetadata: gitStatus({
          revision: 'a'.repeat(64),
          branch: 'agent/work',
          changes: [
            { code: ' M', path: 'src/app.ts' },
            { code: 'MM', path: 'src/app.ts' },
          ],
        }),
      }),
    ).toMatchObject({
      diffFiles: ['src/app.ts'],
      workspaceGitRevision: 'a'.repeat(64),
      workspaceGitAvailable: true,
    });
  });

  it('counts the files of a list the read left out, and says when the full view is too large', () => {
    const job = workspaceGitProjection({
      gitMetadata: {
        available: true,
        revision: 'a'.repeat(64),
        branch: 'agent/work',
        changes: [],
        change_count: 2464,
        changes_omitted: true,
        too_large: true,
      },
    });
    expect(job.diffFiles).toEqual([]);
    expect(job.workspaceGitTooLarge).toBe(true);
    expect(changedFileCount(job)).toBe(2464);
    expect(knownChangeCount(job)).toBe(2464);
  });

  it('knows no count until a read has answered, or when it failed', () => {
    const none = gitStatus({ branch: 'main' });
    expect(knownChangeCount(workspaceGitProjection({ gitMetadataPending: true }))).toBeUndefined();
    expect(knownChangeCount(workspaceGitProjection({ gitMetadata: null }))).toBeUndefined();
    expect(knownChangeCount(workspaceGitProjection({ gitMetadata: none }))).toBe(0);
  });
});
