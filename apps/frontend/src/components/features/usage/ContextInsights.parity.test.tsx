// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getContextInsights,
  type ContextInsightsPage,
  type ConversationContext,
} from '@/lib/api/ownerUsage';

import { ContextInsights } from './ContextInsights';
import { SEARCH_SETTLE_MS } from '@/lib/useSearchText';

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getContextInsights: vi.fn(),
}));

const WEEK = {
  preset: '7d' as const,
  since: '2026-10-23T00:00:00Z',
  until: '2026-10-29T12:00:00Z',
  bucket: 'day' as const,
  first_record_at: null,
};

function row(id: string, repo: string | null): ConversationContext {
  return {
    thread_id: id,
    title: `Conversation ${id}`,
    repo,
    archived: false,
    latest_job_id: `${id}-latest`,
    turns: 2,
    last_turn_at: '2026-10-28T09:00:00Z',
    runtimes: ['claude-code'],
    models: ['m'],
    attempts: 2,
    attempts_profiled: 2,
    main_requests: 4,
    subagent_requests: 0,
    peak_prompt_tokens: 9_000,
    latest_prompt_tokens: 8_000,
    context_window: null,
    compactions: 0,
    usage: null,
    composition: {
      recorded: {
        categories: [{ key: 'tool_results', tokens: 1_200 }],
        total_tokens: 1_200,
        turns: 2,
        turns_profiled: 2,
        turns_truncated: 0,
      },
    },
  };
}

function page(overrides: Partial<ContextInsightsPage> = {}): ContextInsightsPage {
  return {
    period: WEEK,
    generated_at: '2026-10-29T12:00:00Z',
    summary: {
      conversations: 2,
      conversations_observed: 2,
      main_requests: 8,
      subagent_requests: 0,
      compactions: 0,
      peak_prompt_tokens: 9_000,
      deleted_conversation_runs: 0,
      turns: 4,
    },
    profiling: { pending_attempts: 0, pending_capped: false, complete: true },
    conversations: [row('a', 'acme/web'), row('b', null)],
    next_cursor: 'next-1',
    activity: [
      {
        day: '2026-10-27',
        turns: 1,
        conversations: 1,
        main_requests: 2,
        compactions: 0,
        peak_prompt_tokens: 18_000,
        prompt_tokens: 18_000,
      },
      {
        day: '2026-10-28',
        turns: 3,
        conversations: 2,
        main_requests: 6,
        compactions: 1,
        peak_prompt_tokens: 30_000,
        prompt_tokens: 48_000,
      },
    ],
    projects: [
      {
        repo: 'acme/web',
        project_id: null,
        project_name: null,
        conversations: 1,
        turns: 2,
        main_requests: 4,
        compactions: 0,
        peak_prompt_tokens: 9_000,
        last_turn_at: '2026-10-28T09:00:00Z',
      },
      {
        repo: null,
        project_id: null,
        project_name: null,
        conversations: 1,
        turns: 2,
        main_requests: 4,
        compactions: 1,
        peak_prompt_tokens: 9_000,
        last_turn_at: '2026-10-28T09:00:00Z',
      },
    ],
    composition: {
      recorded: {
        categories: [
          { key: 'turn_prompts', tokens: 600 },
          { key: 'tool_results', tokens: 2_400 },
          { key: 'reasoning', tokens: 5 },
        ],
        total_tokens: 3_005,
        turns: 4,
        turns_profiled: 3,
        turns_truncated: 1,
      },
    },
    ...overrides,
  };
}

function show(range: '7d' | 'all' = '7d') {
  return render(
    <LocaleProvider>
      <ContextInsights range={range} />
    </LocaleProvider>,
  );
}

function lastFilters() {
  return vi.mocked(getContextInsights).mock.lastCall![0].filters;
}

beforeEach(() => {
  vi.mocked(getContextInsights).mockResolvedValue(page());
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
  window.localStorage.clear();
});

it('searches the whole range on the server, and later pages keep the search', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
  show();
  const box = await screen.findByRole('searchbox', { name: 'Search tasks' });
  fireEvent.change(box, { target: { value: 'log' } });
  fireEvent.change(box, { target: { value: 'login' } });
  await act(async () => {
    vi.advanceTimersByTime(SEARCH_SETTLE_MS);
  });
  await waitFor(() => expect(lastFilters()).toEqual(expect.objectContaining({ q: 'login' })));
  expect(
    vi.mocked(getContextInsights).mock.calls.filter((call) => call[0].filters?.q === 'log'),
  ).toHaveLength(0);
  expect(await screen.findByText('Matching tasks: 2')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
  await waitFor(() =>
    expect(getContextInsights).toHaveBeenLastCalledWith(
      expect.objectContaining({
        cursor: 'next-1',
        filters: expect.objectContaining({ q: 'login' }),
      }),
    ),
  );
});

it('keeps the rows of Show more when what was typed is taken back, or is a space', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
  vi.mocked(getContextInsights).mockImplementation(async ({ cursor }) =>
    cursor ? page({ conversations: [row('c', null)], next_cursor: null }) : page(),
  );
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Show more' }));
  await screen.findByRole('link', { name: 'Conversation c' });
  const reads = vi.mocked(getContextInsights).mock.calls.length;
  const box = screen.getByRole('searchbox', { name: 'Search tasks' });
  for (const value of ['a', '', ' ']) {
    fireEvent.change(box, { target: { value } });
  }
  await act(async () => {
    vi.advanceTimersByTime(SEARCH_SETTLE_MS);
  });
  expect(getContextInsights).toHaveBeenCalledTimes(reads);
  expect(screen.getByRole('link', { name: 'Conversation c' })).toBeInTheDocument();
});

it('searches at Enter, once, and keeps a space typed after the words', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
  show();
  const box = await screen.findByRole('searchbox', { name: 'Search tasks' });
  const reads = vi.mocked(getContextInsights).mock.calls.length;
  fireEvent.change(box, { target: { value: 'login ' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await act(async () => {
    vi.advanceTimersByTime(SEARCH_SETTLE_MS);
  });
  expect(lastFilters()).toEqual(expect.objectContaining({ q: 'login' }));
  expect(getContextInsights).toHaveBeenCalledTimes(reads + 1);
  expect(box).toHaveValue('login ');
});

it('clears a search still waiting to be sent with the other filters', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
  show();
  fireEvent.click(await screen.findByRole('combobox', { name: 'Project' }));
  fireEvent.click(
    within(screen.getByRole('listbox')).getByRole('option', { name: 'acme/web (1)' }),
  );
  const clear = await screen.findByRole('button', { name: 'Clear filters' });
  const box = screen.getByRole('searchbox', { name: 'Search tasks' });
  fireEvent.change(box, { target: { value: 'login' } });
  fireEvent.click(clear);
  expect(box).toHaveValue('');
  await act(async () => {
    vi.advanceTimersByTime(SEARCH_SETTLE_MS);
  });
  expect(vi.mocked(getContextInsights).mock.calls.filter((call) => call[0].filters?.q)).toEqual([]);
});

it('filters to one project or to the conversations without a repository', async () => {
  show();
  fireEvent.click(await screen.findByRole('combobox', { name: 'Project' }));
  const options = within(screen.getByRole('listbox')).getAllByRole('option');
  expect(options.map((option) => option.textContent)).toEqual([
    'All projects',
    'acme/web (1)',
    'Scratch (1)',
  ]);
  fireEvent.click(options[2]);
  await waitFor(() =>
    expect(lastFilters()).toEqual(expect.objectContaining({ repo: null, temporary: true })),
  );
  fireEvent.click(screen.getByRole('combobox', { name: 'Project' }));
  fireEvent.click(
    within(screen.getByRole('listbox')).getByRole('option', { name: 'acme/web (1)' }),
  );
  await waitFor(() =>
    expect(lastFilters()).toEqual(expect.objectContaining({ repo: 'acme/web', temporary: false })),
  );
});

it('groups by project, with the no-repository bucket, and opens one group', async () => {
  show();
  fireEvent.click(await screen.findByRole('switch', { name: 'Group by project' }));
  expect(screen.queryByRole('link', { name: 'Conversation a' })).not.toBeInTheDocument();
  const groups = screen.getAllByRole('button', { name: 'List tasks' });
  expect(groups).toHaveLength(2);
  const bucket = groups[1].closest('li')!;
  expect(within(bucket).getByText('Scratch')).toBeInTheDocument();
  expect(bucket).toHaveTextContent('Tasks 1 · Runs 2 · Requests 4 · Compactions 1');
  fireEvent.click(groups[1]);
  await waitFor(() =>
    expect(lastFilters()).toEqual(expect.objectContaining({ temporary: true, repo: null })),
  );
  expect(screen.getByRole('switch', { name: 'Group by project' })).not.toBeChecked();
});

it('lists a named project by its name, apart from the conversations without a repository', async () => {
  const [web, scratch] = page().projects!;
  vi.mocked(getContextInsights).mockResolvedValue(
    page({
      projects: [web, scratch, { ...scratch, project_id: 'aproj_1', project_name: 'Checkout' }],
    }),
  );
  show();
  fireEvent.click(await screen.findByRole('combobox', { name: 'Project' }));
  const options = within(screen.getByRole('listbox')).getAllByRole('option');
  expect(options.map((option) => option.textContent)).toEqual([
    'All projects',
    'acme/web (1)',
    'Checkout (1)',
    'Scratch (1)',
  ]);
  fireEvent.click(options[2]);
  const chosen = { repo: null, temporary: false, project: { id: 'aproj_1', name: 'Checkout' } };
  await waitFor(() => expect(lastFilters()).toEqual(expect.objectContaining(chosen)));

  // Nothing of it in the range: it keeps its name, and can still be cleared.
  vi.mocked(getContextInsights).mockResolvedValue(page({ projects: [web] }));
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search tasks' }), {
    target: { value: 'login' },
  });
  await waitFor(() =>
    expect(screen.getByRole('combobox', { name: 'Project' })).toHaveTextContent(/^Checkout$/),
  );
});

it('tells each day of the heatmap and lists the conversations of a chosen day', async () => {
  show();
  const busy = await screen.findByRole('button', {
    name: '2026-10-28: input tokens 48K · requests 6 · runs 3 · tasks 2 · compactions 1',
  });
  expect(screen.getByTitle('2026-10-25: no runs')).toBeInTheDocument();
  fireEvent.click(busy);
  await waitFor(() =>
    expect(lastFilters()).toEqual(expect.objectContaining({ day: '2026-10-28' })),
  );
  expect(busy).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Show every day' }));
  await waitFor(() => expect(lastFilters()).toEqual(expect.objectContaining({ day: null })));
});

it('analyses recorded content only, not the reported input the history already sums', async () => {
  show();
  const chart = await screen.findByRole('region', { name: 'Composition' });
  expect(within(chart).getByText('Recorded content (estimate)')).toBeInTheDocument();
  expect(within(chart).getByText('3,005 tokens recorded')).toBeInTheDocument();
  expect(within(chart).getByText('Tool results')).toBeInTheDocument();
  expect(within(chart).getByText('2,400 · 80%')).toBeInTheDocument();
  expect(within(chart).getByText('5 · <1%')).toBeInTheDocument();
  expect(
    within(chart).getByText(
      'Runs read: 3 of 4 · Runs with clipped records, which are undercounted: 1',
    ),
  ).toBeInTheDocument();
  fireEvent.click(within(chart).getByRole('button', { name: 'About Composition' }));
  expect(screen.getByRole('dialog', { name: 'About Composition' })).toHaveTextContent(
    'For the tokens agents reported, see History.',
  );
  // The page carries the provider's 60K input, 40K cache read and 800 output,
  // but no aggregate of them is drawn here: one bar, the recorded one.
  expect(within(chart).getAllByRole('img')).toHaveLength(1);
  for (const text of [
    /providers reported \(exact\)/,
    /^Input 60K/,
    'Not from cache',
    'Cache read',
  ]) {
    expect(screen.queryByText(text)).not.toBeInTheDocument();
  }
  expect(screen.queryByText(/reported no output/)).not.toBeInTheDocument();
  expect(within(chart).queryByText(/System prompt/)).not.toBeInTheDocument();
  // Each conversation carries its own recorded content.
  const item = screen.getByRole('link', { name: 'Conversation a' }).closest('li')!;
  expect(within(item).getByText('1,200 recorded')).toBeInTheDocument();
});
