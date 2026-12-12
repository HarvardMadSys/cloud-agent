// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getContextInsights,
  type ContextInsightsPage,
  type ConversationContext,
} from '@/lib/api/ownerUsage';
import { ContextInsights } from './ContextInsights';

// Show more keeps focus while a page is read, and while there are more; once
// the last page is read it goes, and focus moves to the first row it added: a
// browser takes focus from a disabled button, and from one removed.

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getContextInsights: vi.fn(),
}));

function row(id: string): ConversationContext {
  return {
    thread_id: id,
    title: `Conversation ${id}`,
    repo: 'org/repo',
    archived: false,
    latest_job_id: `${id}-latest`,
    turns: 3,
    first_turn_at: '2026-10-14T00:00:00Z',
    last_turn_at: '2026-10-15T09:00:00Z',
    runtimes: ['codex'],
    models: ['gpt-5'],
    attempts: 3,
    attempts_profiled: 3,
    main_requests: 40,
    subagent_requests: 0,
    peak_prompt_tokens: 120_000,
    latest_prompt_tokens: 40_000,
    latest_observed_at: '2026-10-15T09:00:00Z',
    context_window: 272_000,
    compactions: 2,
    usage: null,
    composition: null,
  };
}

function page(ids: string[], nextCursor: string | null): ContextInsightsPage {
  return {
    period: {
      preset: 'all',
      since: '2023-01-02T00:00:00Z',
      until: '2026-10-15T12:00:00Z',
      day_timezone: 'UTC',
      bucket: 'month',
      first_record_at: '2023-01-02T08:00:00Z',
    },
    sort: 'recent',
    time_basis: 'job_created_at',
    generated_at: '2026-10-15T12:00:00Z',
    summary: {
      conversations: 5,
      conversations_observed: 5,
      turns: 15,
      main_requests: 200,
      subagent_requests: 0,
      compactions: 10,
      peak_prompt_tokens: 120_000,
      peak_thread_id: 'a',
      deleted_conversation_runs: 0,
    },
    profiling: { pending_attempts: 0, pending_capped: false, refreshed: 0, complete: true },
    conversations: ids.map(row),
    next_cursor: nextCursor,
    filters: { q: '', repo: null, temporary: false, day: null },
    activity: null,
    projects: null,
    composition: null,
  };
}

/** The next page, held until the test answers it. */
function heldPage() {
  let answer!: (value: ContextInsightsPage) => void;
  vi.mocked(getContextInsights).mockReturnValueOnce(
    new Promise((resolve) => {
      answer = resolve;
    }),
  );
  return (value: ContextInsightsPage) => act(async () => answer(value));
}

/** Press Show more as a keyboard user would: it has focus, and it is clicked. */
function pressShowMore() {
  const button = screen.getByRole('button', { name: 'Show more' });
  button.focus();
  fireEvent.click(button);
  return button;
}

const rowOf = (id: string) =>
  screen.getByRole('link', { name: `Conversation ${id}` }).closest('li');

beforeEach(() => {
  vi.mocked(getContextInsights).mockResolvedValueOnce(page(['a', 'b'], 'next-1'));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('keeps focus on Show more while a page is read, and while there are more', async () => {
  render(
    <LocaleProvider>
      <ContextInsights range="all" />
    </LocaleProvider>,
  );
  await screen.findByRole('link', { name: 'Conversation a' });
  const answer = heldPage();
  const button = pressShowMore();
  expect(button).toHaveTextContent('Loading…');
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).toBeEnabled();
  expect(button).toHaveFocus();
  // The first page's read, then this one: a second press reads nothing more.
  fireEvent.click(button);
  expect(getContextInsights).toHaveBeenCalledTimes(2);

  await answer(page(['c'], 'next-2'));
  await screen.findByRole('link', { name: 'Conversation c' });
  expect(button).toHaveTextContent('Show more');
  expect(button).toHaveAttribute('aria-disabled', 'false');
  expect(button).toHaveFocus();
});

it('moves focus to the first row of the last page once Show more is gone', async () => {
  render(
    <LocaleProvider>
      <ContextInsights range="all" />
    </LocaleProvider>,
  );
  await screen.findByRole('link', { name: 'Conversation a' });
  const answer = heldPage();
  pressShowMore();
  await answer(page(['c', 'd'], null));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull());
  expect(rowOf('c')).toHaveFocus();
});
