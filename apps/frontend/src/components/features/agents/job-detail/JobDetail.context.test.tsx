// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { jobUsage } from '@/test/responses';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  createAgentJob,
  getAgentJobUsage,
  getAgentThreadContext,
  getThreadContextCommands,
  type ThreadContextApi,
} from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });
vi.mocked(getThreadContextCommands).mockResolvedValue({
  generated_at: '2026-10-30T09:00:00Z',
  slow_cutoff_ms: 10_000,
  summary: {
    total: 0,
    settled: 0,
    failed: 0,
    failure_rate: null,
    cumulative_ms: 0,
    durations_known: 0,
    durations_missing: 0,
    running: 0,
    unknown: 0,
    duration_basis: 'recorded',
    background: 0,
  },
  coverage: {
    executions_total: 0,
    executions_covered: 0,
    truncated: false,
    copied_jobs_excluded: 0,
    unsupported_runtimes: [],
    results_partial: false,
  },
  counts: { all: 0, failed: 0, slow: 0, background: 0 },
  attention: { slowest: null, failing: null, repeats: null, background: 0 },
  programs: [],
  executions: [],
  page: { total: 0, next_cursor: null },
  program: null,
});

function job(id: string, threadId: string): AgentJob {
  return displayJob({
    id,
    threadId,
    title: `Task ${threadId}`,
  });
}

/** A conversation's view whose largest request names the conversation. */
function contextOf(threadId: string, peak: number): ThreadContextApi {
  const point = {
    index: 0,
    job_id: `job-${threadId}`,
    turn_no: 1,
    attempt_id: 1,
    seq: 1,
    event_id: 9,
    at: '2026-10-29T10:00:00Z',
    prompt_tokens: peak,
    cache_read_tokens: null,
    cache_write_tokens: null,
    uncached_input_tokens: null,
    output_tokens: 5,
    context_window: null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
    categories: null,
    step_ms: null,
    usage_id: null,
  };
  return {
    thread_id: 't1',
    generated_at: '2026-10-29T12:00:00Z',
    latest: { point, compacted_after: false, turn_active: false },
    peak: point,
    turns: [],
    requests: [point],
    compactions: [],
    coverage: {
      attempts_observed: 1,
      main_requests: 1,
      subagent_requests: 0,
    },
    category_keys: [],
    tokens: null,
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
  };
}

beforeEach(() => {
  vi.mocked(getAgentThreadContext).mockImplementation(async (jobId: string) =>
    jobId === 'job-b' ? contextOf('thread-b', 8_765) : contextOf('thread-a', 4_321),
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
    jobUsage({ input_tokens: 48_900, normalized_input_tokens: 48_900, output_tokens: 474 }),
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
