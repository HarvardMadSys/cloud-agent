// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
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
import { FamilyStatusIcon } from './FamilyStatusIcon';
import { forkTree } from './sidebarTree';
import { conversationRow } from './useConversationList';

afterEach(cleanup);

function row(id: string, from: string | null, state: 'idle' | 'running', waits = false) {
  return conversationRow({
    job: jobRow({
      id,
      thread_id: id,
      task_prompt: id,
      state: state === 'idle' ? 'succeeded' : 'running',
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
  return <FamilyStatusIcon tree={tree} job={root.job} />;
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
  render(<FamilyStatusIcon tree={tree} job={parent.job} />);
  expect(screen.getByRole('img')).toHaveAccessibleName(name);
});
