import { expect, it } from 'vitest';

import type { FileRestoreApi } from '@/lib/api/agents/fileRestores';
import { fileChanges, fileRestore } from '@/test/fileRestores';
import { restoresByRun } from './restoredFiles';
import { repeatableRestore, restoreKinds, undoableRestore } from './reversals';

const RUNS = [
  { id: 'run-1', created_at: '2026-12-27T10:00:00Z' },
  { id: 'run-2', created_at: '2026-12-27T11:00:00Z' },
];
const at = (time: string, id = time) =>
  fileRestore({ id, requested_at: `2026-12-27T${time}:00.5+00:00` });

it('puts each restore after the run it followed, in the order they were made', () => {
  const byRun = restoresByRun(RUNS, [at('12:00'), at('11:30'), at('10:30'), at('09:00')]);
  expect([...byRun].map(([run, restores]) => [run, restores.map((restore) => restore.id)])).toEqual(
    [
      ['run-1', ['10:30']],
      ['run-2', ['11:30', '12:00']],
    ],
  );
});

it('shows a fork the restore it was made right after', () => {
  const copy = (turn: number) => ({
    id: `copy-${turn}`,
    turn_no: turn,
    created_at: '2026-12-27T11:00:00Z',
    forked_from_job_id: `run-${turn}`,
  });
  const before = (turn_no: number, id: string, reverses: string | null = null) =>
    fileRestore({
      id,
      turn_no,
      reverses,
      requested_at: '2026-12-27T10:59:30Z',
      finished_at: '2026-12-27T10:59:31Z',
    });
  const shown = (restores: FileRestoreApi[]) =>
    restoresByRun([copy(1), copy(2)], restores)
      .get('copy-2')
      ?.map((restore) => restore.id);
  expect(shown([at('11:30'), before(3, 'rewind')])).toEqual(['rewind', '11:30']);
  // Too long before, so that runs may have come between.
  const early = { requested_at: '2026-12-27T10:30:00Z', finished_at: '2026-12-27T10:30:01Z' };
  expect(shown([{ ...before(3, 'early'), ...early }])).toBeUndefined();
  // To another point, undone since, or not the last one.
  expect(shown([before(2, 'other')])).toBeUndefined();
  expect(shown([before(3, 'undone', 'rewind'), before(3, 'rewind')])).toBeUndefined();
  expect(shown([before(1, 'later'), before(3, 'rewind')])).toBeUndefined();
});

it('leaves out a restore that did nothing, but not one whose answer never came', () => {
  const idle = fileRestore({ id: 'idle', changes: fileChanges() });
  const unknown = fileRestore({
    id: 'unknown',
    changes: fileChanges(),
    complete: false,
    finished_at: null,
  });
  const byRun = restoresByRun(RUNS, [idle, unknown]);
  expect(byRun.get('run-2')?.map((restore) => restore.id)).toEqual(['unknown']);
});

it('offers to undo the last restore that did something', () => {
  const idle = fileRestore({ id: 'idle', changes: fileChanges() });
  const last = fileRestore({ id: 'last' });
  const first = fileRestore({ id: 'first' });
  expect(undoableRestore([idle, last, first])).toBe('last');
  expect(undoableRestore([])).toBeNull();
  const unknown = fileRestore({ complete: false, reversible: false, finished_at: null });
  expect(undoableRestore([unknown, last])).toBeNull();
});

it('sends an unanswered restore again only while nothing came after it', () => {
  const unknown = (time: string) => ({
    ...at(time, 'unknown'),
    complete: false,
    finished_at: null,
  });
  expect(repeatableRestore(RUNS, [unknown('12:00')])).toBe('unknown');
  expect(repeatableRestore(RUNS, [unknown('10:30')])).toBeNull();
  expect(repeatableRestore(RUNS, [at('12:30'), unknown('12:00')])).toBeNull();
  expect(repeatableRestore(RUNS, [at('12:00')])).toBeNull();
});

it('tells a restore, its undoing and the undoing of that apart', () => {
  const chain = [
    { ...at('12:03', 'd'), reverses: 'c' },
    { ...at('12:02', 'c'), reverses: 'b' },
    { ...at('12:01', 'b'), reverses: 'a' },
    at('12:00', 'a'),
  ];
  expect([...restoreKinds(chain).values()]).toEqual(['restore', 'undo', 'again', 'undo']);
});
