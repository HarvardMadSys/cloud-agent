import { describe, expect, it } from 'vitest';
import { jobRow } from '@/test/agentJobs';
import type { AgentThreadApi, AgentThreadEventApi } from './agents';
import {
  createShownTasks,
  SHOWN_TASKS_MAX,
  SHOWN_TASKS_MAX_SIZE,
  type ShownTask,
} from './shownTasks';

function task(name: string, { text = '', job = name }: { text?: string; job?: string } = {}) {
  const row = jobRow({ id: job, thread_id: `thread-${name}`, title: name, archived_at: null });
  return {
    job: row,
    thread: { thread_id: row.thread_id, jobs: [row], messages: [] } as unknown as AgentThreadApi,
    events: [{ id: 1, job_id: job, payload: { text } }] as unknown as AgentThreadEventApi[],
    after: 1,
    ended: true,
    prompts: new Map(),
  } satisfies ShownTask;
}

describe('the tasks shown last', () => {
  it('keeps the last few, dropping the one shown longest ago', () => {
    const tasks = createShownTasks();
    const names = Array.from({ length: SHOWN_TASKS_MAX }, (_, index) => `task-${index}`);
    for (const name of names) tasks.keep(task(name));
    // Shown again, the first is the newest.
    tasks.keep(task(names[0]));
    tasks.keep(task('one-more'));
    expect(tasks.get(names[0])).toBeDefined();
    expect(tasks.get(names[1])).toBeUndefined();
    expect(tasks.recent(3)).toEqual(['one-more', names[0], names.at(-1)]);
  });

  it('holds one entry for a conversation: the turn shown last', () => {
    const tasks = createShownTasks();
    tasks.keep(task('a', { job: 'turn-1' }));
    tasks.keep(task('a', { job: 'turn-2' }));
    expect(tasks.get('turn-1')).toBeUndefined();
    expect(tasks.get('turn-2')?.job.id).toBe('turn-2');
    expect(tasks.recent(5)).toEqual(['turn-2']);
  });

  it('finds a conversation by any turn it had, or is said to have had since', () => {
    const tasks = createShownTasks();
    const kept = task('a', { job: 'turn-2' });
    kept.thread.jobs = [jobRow({ id: 'turn-1', thread_id: 'thread-a' }), ...kept.thread.jobs];
    tasks.keep(kept);
    expect(tasks.get('turn-1')?.job.id).toBe('turn-2');
    expect(tasks.get('turn-3')).toBeUndefined();
    tasks.addTurn('thread-a', 'turn-3');
    tasks.addTurn('thread-b', 'turn-4');
    expect(tasks.get('turn-3')?.job.id).toBe('turn-2');
    expect(tasks.get('turn-4')).toBeUndefined();
    // The server refused the turn: the conversation is gone, or no longer the reader's.
    tasks.forget('turn-3');
    expect(tasks.get('turn-2')).toBeUndefined();
  });

  it('bounds what the transcripts hold together, and refuses one too long by itself', () => {
    const tasks = createShownTasks();
    const third = 'x'.repeat(SHOWN_TASKS_MAX_SIZE / 3);
    for (const name of ['a', 'b', 'c']) tasks.keep(task(name, { text: third }));
    expect(tasks.recent(5)).toEqual(['c', 'b']);

    tasks.keep(task('huge', { text: 'x'.repeat(SHOWN_TASKS_MAX_SIZE) }));
    expect(tasks.recent(5)).toEqual(['c', 'b']);
    // What it had before is behind by more than a read would add.
    tasks.keep(task('c', { text: 'x'.repeat(SHOWN_TASKS_MAX_SIZE) }));
    expect(tasks.recent(5)).toEqual(['b']);
  });

  it('forgets a conversation that was deleted, and does not take it back', () => {
    const tasks = createShownTasks();
    tasks.keep(task('a'));
    tasks.changed('thread-a', { deleted: true });
    expect(tasks.get('a')).toBeUndefined();
    // Its page was still on screen, and is left after the deletion.
    tasks.keep(task('a'));
    expect(tasks.get('a')).toBeUndefined();
  });

  it('forgets a conversation when one of its turns was deleted', () => {
    const tasks = createShownTasks();
    tasks.keep(task('a'));
    tasks.keep(task('b'));
    tasks.deletedJob('a');
    tasks.keep(task('a'));
    expect(tasks.recent(5)).toEqual(['b']);
  });

  it('forgets a task the server refused, until it has been read again', () => {
    const tasks = createShownTasks();
    tasks.keep(task('a'));
    tasks.forget('a');
    expect(tasks.get('a')).toBeUndefined();
    tasks.keep(task('a'));
    expect(tasks.get('a')).toBeDefined();
  });

  it('follows a new title, and drops a task that was archived or restored', () => {
    const tasks = createShownTasks();
    const kept = task('a');
    tasks.keep(kept);
    tasks.changed('thread-a', { archived: false, title: 'Renamed' });
    expect(tasks.get('a')?.job.title).toBe('Renamed');
    // The page's own state is left as it was.
    expect(kept.job.title).toBe('a');
    tasks.changed('thread-a', { archived: true });
    expect(tasks.get('a')).toBeUndefined();
  });

  it('does not keep a page left before it had read that its task was archived or restored', () => {
    const tasks = createShownTasks();
    tasks.changed('thread-a', { archived: true });
    tasks.keep(task('a'));
    expect(tasks.get('a')).toBeUndefined();
    // Opened again, it was read since.
    tasks.keep({ ...task('a'), job: { ...task('a').job, archived_at: '2026-10-01T00:00:00Z' } });
    expect(tasks.get('a')).toBeDefined();
    tasks.changed('thread-a', { archived: false });
    tasks.keep({ ...task('a'), job: { ...task('a').job, archived_at: '2026-10-01T00:00:00Z' } });
    expect(tasks.get('a')).toBeUndefined();
  });

  it('holds nothing once cleared', () => {
    const tasks = createShownTasks();
    tasks.keep(task('a'));
    tasks.clear();
    expect(tasks.get('a')).toBeUndefined();
    expect(tasks.recent(5)).toEqual([]);
  });
});
