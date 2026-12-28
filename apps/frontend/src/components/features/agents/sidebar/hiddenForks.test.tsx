// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { useEffect, useState, type ComponentProps } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { jobRow } from '@/test/agentJobs';

/** Like the real read: nothing is known until an answer comes, and a remount asks again. */
const reads = vi.hoisted(() => ({
  asked: [] as string[],
  answers: new Map<string, (waits: boolean) => void>(),
}));
vi.mock('./useSessionReview', () => ({
  useSessionReview: ({ id }: { id: string }) => {
    const [waits, setWaits] = useState(false);
    useEffect(() => {
      reads.asked.push(id);
      reads.answers.set(id, setWaits);
    }, [id]);
    return waits;
  },
}));
import { RowMark } from '@/test/rowMark';
import { hiddenUnread, useHiddenForks } from './hiddenForks';
import { forkTree, type TreeRow } from './sidebarTree';
import { conversationRow } from './useConversationList';

afterEach(cleanup);

/** The mark as a row draws it. */
function FamilyMark({
  tree,
  ...own
}: ComponentProps<typeof RowMark> & { tree: TreeRow | undefined }) {
  const { forks, reads } = useHiddenForks(tree, own);
  return (
    <>
      {reads}
      <RowMark {...own} forks={forks} />
    </>
  );
}

function row(
  id: string,
  from: string | null,
  state: 'idle' | 'running' | 'queued' | 'failed',
  waits = false,
) {
  return conversationRow({
    job: jobRow({
      id,
      thread_id: id,
      task_prompt: id,
      state: state === 'idle' ? 'succeeded' : state,
      conversation_state: state,
      waiting_for_sign_in: waits,
    }),
    title: id,
    archived: false,
    last_activity_at: null,
    forked_from_thread_id: from,
  });
}
const root = row('root', null, 'idle');
/** The folded parent's mark, its forks in the given order of activity. */
function mark(...forks: string[]) {
  const rows = [root, ...forks.map((id) => row(id, 'root', 'running'))];
  const [tree] = forkTree(rows, { folded: ['root'] });
  return <FamilyMark tree={tree} job={root.job} />;
}

it('keeps showing a waiting fork, without a new read, when the forks change order', () => {
  const { rerender } = render(mark('one', 'two'));
  expect(screen.getByRole('img')).toHaveAccessibleName(/^A fork is running/);
  act(() => reads.answers.get('two')!(true));
  expect(screen.getByRole('img')).toHaveAccessibleName(/^A fork is waiting for your answer/);
  rerender(mark('two', 'one'));
  rerender(mark('three', 'two', 'one'));
  expect(screen.getByRole('img')).toHaveAccessibleName(/^A fork is waiting for your answer/);
  expect(reads.asked).toEqual(['one', 'two', 'three']);
  rerender(mark('three', 'one'));
  expect(screen.getByRole('img')).toHaveAccessibleName(/^A fork is running/);
});

it.each([
  [
    'a fork that waits for a sign-in, before one that runs',
    false,
    true,
    /^A fork is waiting for sign-in/,
  ],
  ['its own wait for a sign-in, before a fork that runs', true, false, /^Waiting for sign-in/],
])('shows %s', (_case, own, fork, name) => {
  const parent = row('root', null, 'running', own);
  const [tree] = forkTree(
    [parent, row('one', 'root', 'running', fork), row('two', 'root', 'running')],
    {
      folded: ['root'],
    },
  );
  render(<FamilyMark tree={tree} job={parent.job} />);
  expect(screen.getByRole('img')).toHaveAccessibleName(name);
});

it.each([
  [
    'its own run, before a fork’s unread result',
    'running',
    { forksUnread: 'unread' },
    [],
    'running',
  ],
  [
    'a fork’s unread result, before one that runs',
    'idle',
    { forksUnread: 'unread' },
    ['one'],
    'unread',
  ],
  ['its own unread result, before a fork that runs', 'idle', { unread: true }, ['one'], 'unread'],
  ['its own question, before all else', 'running', { review: true }, ['one'], 'needsYou'],
  ['a fork that runs, once every result is read', 'idle', {}, ['one'], 'running'],
  ['a fork that runs, before its own place in the queue', 'queued', {}, ['one'], 'running'],
  ['its own failure, once nothing else is new', 'failed', {}, [], 'failed'],
  [
    'a fork’s unread result, before its own failure that was read',
    'failed',
    { forksUnread: 'unread' },
    [],
    'unread',
  ],
  [
    'a fork’s new failure, before its own unread result',
    'idle',
    { unread: true, forksUnread: 'failed' },
    ['one'],
    'failed',
  ],
  [
    'its own new failure, before a fork’s unread result',
    'failed',
    { unread: true, forksUnread: 'unread' },
    ['one'],
    'failed',
  ],
] as const)('has one mark, for %s', (_case, own, news, forks, expected) => {
  const parent = row('root', null, own);
  const [tree] = forkTree([parent, ...forks.map((id) => row(id, 'root', 'running'))], {
    folded: ['root'],
  });
  render(<FamilyMark tree={tree} job={parent.job} {...news} />);
  expect(screen.getByRole('img')).toHaveAttribute('data-mark', expected);
});

it('tells a hidden fork’s failure from a result, and leaves out the open fork and what was read', () => {
  const forks = [row('done', 'root', 'idle'), row('failed', 'root', 'failed')];
  const [tree] = forkTree([row('root', null, 'idle'), ...forks], { folded: ['root'] });
  expect(hiddenUnread(tree, null, () => true)).toBe('failed');
  expect(hiddenUnread(tree, forks[1].key, () => true)).toBe('unread');
  expect(hiddenUnread(tree, null, () => false)).toBeUndefined();
});

it('fades a mark in only where it takes another’s place', () => {
  const { container, rerender } = render(<FamilyMark tree={undefined} job={root.job} unread />);
  expect(container.querySelector('.ui-icon-in')).toBeNull();
  const running = row('root', null, 'running');
  rerender(<FamilyMark tree={undefined} job={running.job} />);
  expect(container.querySelector('.ui-icon-in')).not.toBeNull();
});
