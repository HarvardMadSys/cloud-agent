import { describe, expect, it } from 'vitest';

import { RUNNING_JOB as JOB } from '@/test/agentJobs';

import { attachedFiles } from './attachedFiles';
import { displayHistoryTurn } from './threadAdapter';

// A stored turn keeps the files its prompt carried, for the chips over it.

describe('the files a turn’s prompt carried', () => {
  it('are named by path and size, and absent when there were none', () => {
    expect(
      attachedFiles({
        attachments: [
          { id: 3, path: 'specs/api.md', content_type: 'text/markdown', size_bytes: 9 },
        ],
      }),
    ).toEqual([{ path: 'specs/api.md', sizeBytes: 9 }]);
    expect(attachedFiles({ attachments: [] })).toBeUndefined();
    expect(attachedFiles({})).toBeUndefined();
  });

  it('go with a stored turn', () => {
    const job = { ...JOB, attachments: [{ id: 1, path: 'style_guide.md', size_bytes: 2048 }] };
    expect(displayHistoryTurn(job, [], []).attachments).toEqual([
      { path: 'style_guide.md', sizeBytes: 2048 },
    ]);
    expect(displayHistoryTurn(JOB, [], [])).not.toHaveProperty('attachments');
  });
});
