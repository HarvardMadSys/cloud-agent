import { describe, expect, it } from 'vitest';

import { workspaceGitProjection } from '../adapt/workspaceGit';
import { knownChangeCount } from '../conversationJob';
import { deletedWorkspacePaths, fullViewStatus } from './workspaceGitMetadata';

describe('workspace Git metadata', () => {
  it('counts and names a full view’s files by its patch, one for each rename', () => {
    const patch = [
      'diff --git a/kept.ts b/kept.ts',
      '@@ -1 +1 @@',
      '-old',
      '+new',
      'diff --git a/gone.ts b/gone.ts',
      'deleted file mode 100644',
      'diff --git "a/caf\\303\\251.ts" b/moved.ts',
      'similarity index 100%',
      'rename from "caf\\303\\251.ts"',
      'rename to moved.ts',
    ].join('\n');
    const status = fullViewStatus({
      available: true,
      revision: 'a'.repeat(64),
      branch: 'agent/work',
      // Uncommitted changes only.
      changes: [{ code: ' M', path: 'kept.ts' }],
      change_count: 1,
      patch,
      commits: [],
      left_out: [],
    });

    expect(status).toMatchObject({ available: true, revision: 'a'.repeat(64), change_count: 3 });
    expect(status).not.toHaveProperty('patch');
    const job = workspaceGitProjection({ gitMetadata: status });
    expect(job.diffFiles).toEqual(['kept.ts', 'gone.ts', 'moved.ts']);
    expect(knownChangeCount(job)).toBe(3);
    expect([...deletedWorkspacePaths(undefined, job.workspaceGitChanges)]).toEqual([
      'gone.ts',
      'café.ts',
    ]);
  });

  it('counts and names what the patch had to leave out', () => {
    const status = fullViewStatus({
      available: true,
      revision: null,
      branch: 'main',
      changes: [],
      change_count: 0,
      patch: 'diff --git a/kept.ts b/kept.ts\n@@ -1 +1 @@\n-old\n+new',
      left_out: [
        { path: 'app/', reason: 'no_commit' },
        { path: 'dev.key', reason: 'unreadable' },
      ],
      commits: [],
    });

    expect(status.change_count).toBe(3);
    expect(workspaceGitProjection({ gitMetadata: status }).diffFiles).toEqual([
      'kept.ts',
      'app/',
      'dev.key',
    ]);
  });

  it('combines patch and metadata deletions into unreadable live paths', () => {
    const deleted = deletedWorkspacePaths(
      [
        {
          path: 'from-patch.ts',
          add: 0,
          del: 1,
          lines: [{ marker: 'hunk', text: 'deleted file mode 100644' }],
        },
      ],
      [{ code: ' D', path: 'from-status.ts' }],
    );

    expect([...deleted]).toEqual(['from-patch.ts', 'from-status.ts']);
  });
});
