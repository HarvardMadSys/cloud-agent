// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { TaskRow, type RowActions } from './SidebarRows';
import type { AgentJob } from '../types';

vi.mock('./useSessionReview', () => ({ useSessionReview: () => null }));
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
  sandbox: '',
  attempts: [],
  events: [],
  diffFiles: [],
  gates: [],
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
