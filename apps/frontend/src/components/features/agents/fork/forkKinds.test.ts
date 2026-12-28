import { describe, expect, it } from 'vitest';
import { copiedFiles } from './forkKinds';

const BEGAN = '2026-12-28T10:00:00Z';
const NOTHING = { id: 'anchor', started_at: null, files_saved: null, forked_from_job_id: null };

describe('the files a copy gets', () => {
  it.each([
    ['those of now after the last run', [], 'latest'],
    ['those saved before the next run', [{ started_at: BEGAN, files_saved: true }], 'then'],
    ['those of now if none were saved', [{ started_at: BEGAN, files_saved: false }], 'unsaved'],
    ['those of now if saving is off', [{ started_at: BEGAN }], 'unsaved'],
    [
      'those saved before a run copied from another chat',
      [{ forked_from_job_id: 'x', files_saved: true }],
      'then',
    ],
    [
      'not decided by a run that never began',
      [{}, { started_at: BEGAN, files_saved: true }],
      'then',
    ],
    ['those of now if only such a run follows', [{}], 'latest'],
  ] as const)('are %s', (_name, later, files) => {
    const runs = [NOTHING, ...later.map((run, at) => ({ ...NOTHING, id: `later-${at}`, ...run }))];
    expect(copiedFiles(runs, 'anchor')).toBe(files);
  });

  it('are those of now where the runs are not known', () => {
    expect(copiedFiles([], 'anchor')).toBe('latest');
  });
});
