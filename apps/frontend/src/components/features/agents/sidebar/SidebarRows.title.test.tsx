// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { TaskRow, type RowActions } from './SidebarRows';
import type { AgentJob } from '../types';
import type { AgentJobApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { conversationRow } from './useConversationList';

vi.mock('./useSessionReview', () => ({ useSessionReview: () => false }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ prefetch: vi.fn() }) }));
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch: _prefetch,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null }) => (
    <a href={typeof href === 'string' ? href : ''} {...props}>
      {children}
    </a>
  ),
}));

// An automatic title is up to 80 characters, more than a sidebar row shows.
const TITLE = 'Take a look at this rattle-lang.org/…/examples and list what is missing';
const JOB: AgentJob = {
  id: 'job-1',
  threadId: 'job-1',
  turnNo: 1,
  title: TITLE,
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repo',
  baseSha: 'abcdef1',
  branch: 'agent/job-1',
  runtime: 'claude-code',
  model: 'model',
  attempts: [],
  events: [],
  diffFiles: [],
};
const ACTIONS: RowActions = {
  activeKey: null,
  isUnread: () => false,
  onRead: vi.fn(),
  archiving: null,
  pinning: null,
  deleting: null,
  onArchive: vi.fn(),
  onSetPinned: vi.fn(),
  onDelete: vi.fn(),
};
afterEach(cleanup);

it('keeps the whole title and lets the row width cut it, with the title in the tooltip', () => {
  render(
    <TaskRow
      {...ACTIONS}
      row={{ key: JOB.threadId, job: JOB, jobIds: [JOB.id], lastActivityAt: null, archived: false }}
    />,
  );

  const link = screen.getByRole('link', { name: TITLE });
  expect(link.getAttribute('title')).toContain(TITLE);
  const text = screen.getByText(TITLE);
  // Tailwind's `truncate` on the title's box: one line, an ellipsis where the
  // row ends, and no character count.
  expect(text.closest('.truncate')).not.toBeNull();
  expect(text.closest('.truncate')).toHaveClass('min-w-0', 'flex-1');
});

it('marks a copied conversation before its title, where the row cannot cut the mark off', () => {
  const fork = { ...JOB, id: 'job-2', threadId: 'job-2', title: `${TITLE} (fork)` };
  render(
    <>
      <TaskRow
        {...ACTIONS}
        row={{
          key: JOB.threadId,
          job: JOB,
          jobIds: [JOB.id],
          lastActivityAt: null,
          archived: false,
        }}
      />
      <TaskRow
        {...ACTIONS}
        row={{
          key: fork.threadId,
          job: fork,
          jobIds: [fork.id],
          lastActivityAt: null,
          archived: false,
          forked: true,
        }}
      />
    </>,
  );

  const original = screen.getByRole('link', { name: TITLE });
  const copy = screen.getByRole('link', { name: `${TITLE} (fork)` });
  expect(original.querySelector('svg[aria-label="Fork"]')).toBeNull();
  const box = within(copy).getByText(`${TITLE} (fork)`, { exact: false }).closest('.truncate');
  const mark = copy.querySelector('svg[aria-label="Fork"]');
  expect(mark).toHaveClass('shrink-0');
  expect(box?.previousElementSibling).toBe(mark);
  expect(mark).toHaveAttribute('aria-hidden', 'true');
});

it('takes the mark from a conversation whose title a Fork copied, and only from one', () => {
  const api = { ...jobRow({ id: 'job-3', thread_id: 'thread-3' }), title: TITLE };
  const row = (title_source: AgentJobApi['title_source']) =>
    conversationRow({
      job: { ...api, title_source },
      title: TITLE,
      archived: false,
      last_activity_at: null,
    }).forked;

  expect(row('inherited')).toBe(true);
  for (const source of ['fallback', 'generated', 'manual', null, undefined] as const)
    expect(row(source)).toBe(false);
});

it('lets a screen reader hear the mark when the copied title lost its "(fork)"', () => {
  const long = 'x'.repeat(160);
  render(
    <TaskRow
      {...ACTIONS}
      row={{
        key: 'job-4',
        job: { ...JOB, id: 'job-4', threadId: 'job-4', title: long },
        jobIds: ['job-4'],
        lastActivityAt: null,
        archived: false,
        forked: true,
      }}
    />,
  );

  const copy = screen.getByRole('link', { name: `${long} (Fork)` });
  expect(within(copy).getByRole('img', { name: 'Fork' })).not.toHaveAttribute('aria-hidden');
});

it.each(['fork of run 2', 'rewind to run 1'])(
  'names a copy titled "(%s)" by its title alone',
  (suffix) => {
    const title = `${TITLE} (${suffix})`;
    render(
      <TaskRow
        {...ACTIONS}
        row={{
          key: 'job-5',
          job: { ...JOB, id: 'job-5', threadId: 'job-5', title },
          jobIds: ['job-5'],
          lastActivityAt: null,
          archived: false,
          forked: true,
        }}
      />,
    );

    const copy = screen.getByRole('link', { name: title });
    expect(copy.querySelector('svg[aria-label="Fork"]')).toHaveAttribute('aria-hidden', 'true');
  },
);
