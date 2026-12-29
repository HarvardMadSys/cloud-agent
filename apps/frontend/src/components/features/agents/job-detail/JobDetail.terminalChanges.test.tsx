// @vitest-environment jsdom
import '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { JobDetail } from './JobDetail';
import { onWorkspaceGitNews } from '@/components/features/agents/workspace/workspaceGitNews';

// A file made by a command in a terminal has no turn to report it.

const JOB = displayJob({ id: 'ajob_terminal', threadId: 'athr_terminal' });
const news = vi.fn();
let stop: () => void;

afterEach(() => {
  stop();
  cleanup();
  news.mockReset();
});

function openWorkspace(job = JOB) {
  stop = onWorkspaceGitNews(news);
  render(<JobDetail job={job} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
  const views = screen.getByRole('tablist', { name: 'Workspace views' });
  return (name: string) => fireEvent.click(within(views).getByRole('tab', { name }));
}

it('says that the files may have changed when the owner leaves the terminals, for another tab or the page', async () => {
  const show = openWorkspace();
  show('Files');
  show('Terminal');
  expect(news).not.toHaveBeenCalled();

  show('Git');
  expect(news).toHaveBeenCalledExactlyOnceWith({ threadId: 'athr_terminal' });

  show('Terminal');
  fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
  expect(news).toHaveBeenCalledTimes(2);
});

it('says nothing of an archived task, which has no terminals', () => {
  const show = openWorkspace({ ...JOB, archivedAt: '2026-12-20T00:00:00Z' });
  show('Terminal');
  show('Files');
  expect(news).not.toHaveBeenCalled();
});
