// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getContextInsights,
  type ContextInsightsPage,
  type ConversationContext,
} from '@/lib/api/ownerUsage';
import { ContextInsights } from './ContextInsights';
import { expectWaiting, held, press } from '@/test/heldRequest';

// A browser takes focus from a disabled button, and from one removed.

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
    last_turn_at: '2026-10-15T09:00:00Z',
    runtimes: ['codex'],
    models: ['gpt-5'],
    attempts: 3,
    attempts_profiled: 3,
    main_requests: 40,
    subagent_requests: 0,
    peak_prompt_tokens: 120_000,
    latest_prompt_tokens: 40_000,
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
      bucket: 'month',
      first_record_at: '2023-01-02T08:00:00Z',
    },
    generated_at: '2026-10-15T12:00:00Z',
    summary: {
      conversations: 5,
      conversations_observed: 5,
      main_requests: 200,
      subagent_requests: 0,
      compactions: 10,
      peak_prompt_tokens: 120_000,
      deleted_conversation_runs: 0,
      turns: 15,
    },
    profiling: { pending_attempts: 0, pending_capped: false, complete: true },
    conversations: ids.map(row),
    next_cursor: nextCursor,
    activity: null,
    projects: null,
    composition: null,
  };
}

function heldPage() {
  const answer = held<ContextInsightsPage>();
  vi.mocked(getContextInsights).mockReturnValueOnce(answer.promise);
  return (value: ContextInsightsPage) => act(async () => answer.resolve(value));
}

function pressShowMore() {
  const button = screen.getByRole('button', { name: 'Show more' });
  press(button);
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
  expectWaiting(button, getContextInsights, 2);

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
