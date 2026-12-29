// @vitest-environment jsdom
import { answerQueue, did } from '@/test/jobDetailPage';
import { commandsPage } from '@/test/contextCalls';
import { displayJob } from '@/test/displayJob';
import { jobUsage } from '@/test/responses';
import { contextPoint, threadContext } from '@/test/threadContext';
import { answer, text } from '@/test/trajectories';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  createAgentJob,
  getAgentJobUsage,
  getAgentThreadContext,
  getThreadContextCommands,
} from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });
vi.mocked(getThreadContextCommands).mockResolvedValue(commandsPage([]));

function job(id: string, threadId: string): AgentJob {
  return displayJob({
    id,
    threadId,
    title: `Task ${threadId}`,
  });
}

/** A conversation whose only request took `size` tokens. */
const contextOf = (size: number) =>
  threadContext({ requests: [contextPoint(0, { prompt_tokens: size })] });

beforeEach(() => {
  vi.mocked(getAgentThreadContext).mockImplementation(async (jobId: string) =>
    jobId === 'job-b' ? contextOf(8_765) : contextOf(4_321),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  sessionStorage.clear();
});

function contextView(): HTMLElement {
  return within(screen.getByRole('navigation', { name: 'Run views' })).getByRole('button', {
    name: 'context',
  });
}

function workspacePane(): HTMLElement {
  return document.getElementById('job-workspace-pane')!;
}

it('/context opens the main Context view and sends nothing', async () => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  const box = await screen.findByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: '/context' } });
  expect(screen.getByRole('option', { name: /Context/ })).toBeInTheDocument();
  fireEvent.keyDown(box, { key: 'Enter' });

  expect(contextView()).toHaveAttribute('aria-current', 'page');
  expect(await screen.findAllByText('4.3K')).not.toHaveLength(0);
  expect(workspacePane()).toHaveAttribute('hidden');
  expect(document.getElementById('workspace-panel-context')).toBeNull();
  expect(submitThreadMessage).not.toHaveBeenCalled();
  expect(createAgentJob).not.toHaveBeenCalled();
  expect(box).toHaveValue('');
});

it('keeps the draft that followed the command for the chat', async () => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  const box = await screen.findByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: '/context then fix the login test' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(contextView()).toHaveAttribute('aria-current', 'page'));
  expect(submitThreadMessage).not.toHaveBeenCalled();

  fireEvent.click(
    within(screen.getByRole('navigation', { name: 'Run views' })).getByRole('button', {
      name: 'chat',
    }),
  );
  expect(screen.getByLabelText('Add a follow-up')).toHaveValue('then fix the login test');
  expect(submitThreadMessage).not.toHaveBeenCalled();
});

it('choosing the menu row by keyboard opens it, and Escape only closes the menu', async () => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  const box = await screen.findByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: '/' } });
  fireEvent.keyDown(box, { key: 'Escape' });
  expect(screen.queryByRole('option', { name: /Context/ })).not.toBeInTheDocument();
  expect(contextView()).not.toHaveAttribute('aria-current');
  fireEvent.change(box, { target: { value: '/c' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(contextView()).toHaveAttribute('aria-current', 'page');
  expect(box).toHaveValue('');
});

it('leaves an open workspace on its own tab, which has no Context entry', async () => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  const box = await screen.findByLabelText('Add a follow-up');
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
  const workspace = screen.getByRole('region', { name: 'Task workspace' });
  const tabs = within(workspace).getByRole('tablist', { name: 'Workspace views' });
  expect(within(tabs).queryByRole('tab', { name: 'Context' })).not.toBeInTheDocument();
  fireEvent.click(within(tabs).getByRole('tab', { name: 'Terminal' }));

  fireEvent.change(box, { target: { value: '/context' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(contextView()).toHaveAttribute('aria-current', 'page');
  expect(await screen.findAllByText('4.3K')).not.toHaveLength(0);
  expect(workspacePane()).not.toHaveAttribute('hidden');
  expect(within(tabs).getByRole('tab', { name: 'Terminal' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(getAgentThreadContext).toHaveBeenCalledTimes(1);
});

it.each([
  ['points at', (tab: HTMLElement) => fireEvent.pointerEnter(tab)],
  ['moves focus to', (tab: HTMLElement) => fireEvent.focus(tab)],
])('reads the context once the reader %s its tab, and shows that read', async (_move, toward) => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  await screen.findByLabelText('Add a follow-up');
  expect(getAgentThreadContext).not.toHaveBeenCalled();
  toward(contextView());
  expect(getAgentThreadContext).toHaveBeenCalledTimes(1);
  expect(contextView()).not.toHaveAttribute('aria-current');

  fireEvent.click(contextView());
  expect(await screen.findAllByText('4.3K')).not.toHaveLength(0);
  expect(getAgentThreadContext).toHaveBeenCalledTimes(1);
});

it('opens the step of the request on the trend, by the span that answered it', async () => {
  const answers = [...answer(1, [text('First answer.')]), ...answer(3, [text('Second answer.')])];
  vi.mocked(getAgentThreadContext).mockResolvedValue(
    threadContext({ requests: [contextPoint(0, { job_id: 'job-a', span_id: '1:3' })] }),
  );
  render(<JobDetail {...did(job('job-a', 'thread-a'), answers)} />);
  fireEvent.click(contextView());
  const request = await screen.findByRole('group', { name: 'Request details' });
  fireEvent.click(within(request).getByRole('button', { name: 'Open step' }));
  const details = await screen.findByRole('region', { name: 'Step details' });
  expect(await within(details).findAllByText('Second answer.')).not.toHaveLength(0);
  expect(details).not.toHaveTextContent('First answer.');
  expect(contextView()).not.toHaveAttribute('aria-current');
});

it('reads nothing for the other tabs', async () => {
  render(<JobDetail job={job('job-a', 'thread-a')} />);
  await screen.findByLabelText('Add a follow-up');
  for (const name of ['chat', 'trajectory']) {
    const tab = within(screen.getByRole('navigation', { name: 'Run views' })).getByRole('button', {
      name,
    });
    fireEvent.pointerEnter(tab);
    fireEvent.focus(tab);
  }
  expect(getAgentThreadContext).not.toHaveBeenCalled();
});

it('another conversation never shows the previous one’s context', async () => {
  const { rerender } = render(<JobDetail job={job('job-a', 'thread-a')} />);
  const box = await screen.findByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: '/context' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(await screen.findAllByText('4.3K')).not.toHaveLength(0);

  rerender(<JobDetail key="thread-b" job={job('job-b', 'thread-b')} />);
  fireEvent.click(contextView());
  expect(screen.queryAllByText('4.3K')).toHaveLength(0);
  expect(await screen.findAllByText('8.8K')).not.toHaveLength(0);
  expect(screen.queryAllByText('4.3K')).toHaveLength(0);
  expect(getAgentThreadContext).toHaveBeenLastCalledWith('job-b', expect.anything());
});

it('shows the run’s reported tokens in Context, named by its run, and not under its answer', async () => {
  vi.mocked(getAgentJobUsage).mockResolvedValue(
    jobUsage({ input_tokens: 48_900, prompt_tokens: 48_900, output_tokens: 474 }),
  );
  const answered = { ...job('job-a', 'thread-a'), turnNo: 2 };
  answered.events = [{ kind: 'message', text: 'The fix is ready.' }];
  render(<JobDetail job={answered} />);
  expect(await screen.findByText('The fix is ready.')).toBeInTheDocument();
  await waitFor(() => expect(getAgentJobUsage).toHaveBeenCalled());
  expect(screen.queryByLabelText('Run usage')).not.toBeInTheDocument();
  expect(screen.queryByText(/input tokens/)).not.toBeInTheDocument();

  fireEvent.click(contextView());
  const usage = await screen.findByRole('region', { name: 'Usage' });
  expect(usage).toHaveTextContent(/^Run 2 usage48\.9K input tokens · 474 output tokens$/);
  expect(within(usage).getByRole('button', { name: 'About Run 2 usage' })).toBeVisible();
  expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
});
