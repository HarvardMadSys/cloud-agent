// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import {
  getContextInsights,
  type ContextInsightsPage,
  type ConversationContext,
} from '@/lib/api/ownerUsage';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { deferred } from '@/test/deferred';

import { ContextInsights, PROFILING_RETRY_MS } from './ContextInsights';
import { usageInsights } from './usageReads';

vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<object>()),
  useSignedInAccount: () => 'alice',
}));

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getContextInsights: vi.fn(),
}));

const ALL = {
  preset: 'all' as const,
  since: '2023-01-02T00:00:00Z',
  until: '2026-10-15T12:00:00Z',
  bucket: 'month' as const,
  first_record_at: '2023-01-02T08:00:00Z',
};

function usage(spent: string | null, cacheRead: number | null): AdminUsageAggregate {
  return {
    run_count: 2,
    totals: {
      tokens_in: 100_000,
      tokens_out: 1_000,
      cache_read: cacheRead,
      cache_write: 0,
      reasoning: null,
    },
    unknown_rows: null,
    status_counts: { available: 2, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
  };
}

function row(id: string, overrides: Partial<ConversationContext> = {}): ConversationContext {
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
    peak_prompt_tokens: 120_000,
    latest_prompt_tokens: 40_000,
    context_window: 272_000,
    compactions: 2,
    usage: usage('1.50', 80_000),
    composition: null,
    ...overrides,
  };
}

function page(overrides: Partial<ContextInsightsPage> = {}): ContextInsightsPage {
  return {
    period: ALL,
    generated_at: '2026-10-15T12:00:00Z',
    summary: {
      conversations: 3,
      conversations_observed: 2,
      main_requests: 60,
      subagent_requests: 7,
      compactions: 2,
      peak_prompt_tokens: 120_000,
      deleted_conversation_runs: 4,
    },
    profiling: { pending_attempts: 0, pending_capped: false, complete: true },
    conversations: [
      row('a'),
      row('b', {
        title: null,
        context_window: null,
        peak_prompt_tokens: 30_000,
        compactions: 0,
        usage: usage(null, null),
      }),
    ],
    next_cursor: 'next-1',
    activity: null,
    projects: null,
    composition: null,
    ...overrides,
  };
}

function show(range: 'today' | '7d' | '30d' | 'all' = 'all') {
  return render(
    <LocaleProvider>
      <ContextInsights range={range} />
    </LocaleProvider>,
  );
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

describe('ContextInsights', () => {
  it('lists each conversation’s profile, opens its Context view and states the range-wide totals', async () => {
    show();
    const link = await screen.findByRole('link', { name: 'Conversation a' });
    expect(link).toHaveAttribute('href', '/a-latest?view=context');
    const item = link.closest('li')!;
    expect(within(item).getByText('120K · 40K')).toBeInTheDocument();
    expect(within(item).getByText('of a 272K window')).toBeInTheDocument();
    // Cost stays with each owner's provider: no column shows it.
    expect(within(item).queryByText('$1.50')).not.toBeInTheDocument();
    expect(within(item).getByText('80%')).toBeInTheDocument();
    expect(getContextInsights).toHaveBeenCalledWith(
      expect.objectContaining({ range: 'all', sort: 'recent', limit: 25 }),
    );

    const untitled = (await screen.findByRole('link', { name: 'Untitled task' })).closest('li')!;
    expect(within(untitled).getByText('Window not reported')).toBeInTheDocument();
    expect(within(untitled).getAllByText('—')).toHaveLength(1);
    expect(within(untitled).queryByText('$0')).not.toBeInTheDocument();
    expect(within(untitled).queryByText('0%')).not.toBeInTheDocument();

    expect(await screen.findByText('2 with request sizes recorded')).toBeInTheDocument();
    expect(screen.getByText('+7 by subagents')).toBeInTheDocument();
    expect(
      screen.getByText('Runs in deleted tasks, counted in the usage above but not listed: 4.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /^Everything since Jan 2, 2023, the first UTC day with a run or container\./,
      ),
    ).toBeInTheDocument();
  });

  it('says the cache hit comes from what the agents reported, and claims no cost', async () => {
    show();
    const note = await screen.findByText(/^Sizes are the input tokens of single model requests/);
    expect(note).toHaveTextContent(
      'Cache hit is the share of the input tokens the agents reported that was read from cache',
    );
    expect(note).not.toHaveTextContent(/cost|gateway/i);
  });

  it('shows no counts for a conversation whose requests were not recorded', async () => {
    vi.mocked(getContextInsights).mockResolvedValue(
      page({
        conversations: [
          row('k', {
            peak_prompt_tokens: null,
            latest_prompt_tokens: null,
            context_window: null,
            main_requests: 0,
            compactions: 0,
          }),
        ],
      }),
    );
    show();
    const item = (await screen.findByRole('link', { name: 'Conversation k' })).closest('li')!;
    expect(within(item).getByText('No request sizes recorded')).toBeInTheDocument();
    expect(within(item).getAllByText('—')).toHaveLength(2);
    expect(within(item).queryByText('0')).not.toBeInTheDocument();
  });

  it('says when the provider reported no size, and keeps the counts it has', async () => {
    const unsized = { peak_prompt_tokens: null, latest_prompt_tokens: null, main_requests: 6 };
    vi.mocked(getContextInsights).mockResolvedValue(
      page({
        summary: { ...page().summary, peak_prompt_tokens: null },
        conversations: [
          row('never', { ...unsized, compactions: 0 }),
          row('nowhere', { ...unsized, context_window: null }),
          row('lately', { latest_prompt_tokens: null }),
        ],
      }),
    );
    show();
    const item = async (id: string) =>
      within((await screen.findByRole('link', { name: `Conversation ${id}` })).closest('li')!);
    const never = await item('never');
    expect(never.getByText('Size not reported')).toBeInTheDocument();
    expect(never.getByText('Reported window: 272K')).toBeInTheDocument();
    expect(never.getByText('6')).toBeInTheDocument();
    expect(never.getByText('80%')).toBeInTheDocument();
    const nowhere = await item('nowhere');
    expect(nowhere.getByText('Size not reported')).toBeInTheDocument();
    expect(nowhere.getByText('Window not reported')).toBeInTheDocument();
    const lately = await item('lately');
    expect(lately.getByText('120K · Not reported')).toBeInTheDocument();
    const largest = screen.getByText('Largest request', { selector: 'dt' }).parentElement!;
    expect(largest).toHaveTextContent('Size not reported');
  });

  it('says the ranking is incomplete and asks again until it is', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], shouldAdvanceTime: true });
    vi.mocked(getContextInsights)
      .mockResolvedValueOnce(
        page({
          profiling: {
            pending_attempts: 120,
            pending_capped: false,
            complete: false,
          },
        }),
      )
      .mockResolvedValue(page());
    const arm = vi.spyOn(window, 'setTimeout');
    show();
    expect(
      await screen.findByText(/Attempts still to read: 120\. Numbers and order can change/),
    ).toBeInTheDocument();
    // The retry is armed by an effect that runs after the page is shown, not
    // with it; advancing the clock before then would skip the retry.
    await waitFor(() => expect(arm).toHaveBeenCalledWith(expect.any(Function), PROFILING_RETRY_MS));
    await act(async () => {
      vi.advanceTimersByTime(PROFILING_RETRY_MS);
    });
    await waitFor(() => expect(getContextInsights).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByText(/Attempts still to read/)).not.toBeInTheDocument(),
    );
  });

  describe('while runs are still being read', () => {
    const PENDING = { pending_attempts: 9, pending_capped: false, complete: false };
    const ids = (from: number, count: number) =>
      Array.from({ length: count }, (_, index) => row(`${from + index}`));
    const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    });

    it('asks again as soon as a tab hidden meanwhile is shown', async () => {
      vi.mocked(getContextInsights).mockResolvedValue(page({ profiling: PENDING }));
      show();
      await pass(0);
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
      const state = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
      fireEvent(document, new Event('visibilitychange'));
      await pass(PROFILING_RETRY_MS * 4);
      expect(getContextInsights).toHaveBeenCalledTimes(1);

      hidden.mockReturnValue(false);
      state.mockReturnValue('visible');
      fireEvent(document, new Event('visibilitychange'));
      await pass(0);
      expect(getContextInsights).toHaveBeenCalledTimes(2);
      await pass(PROFILING_RETRY_MS);
      expect(getContextInsights).toHaveBeenCalledTimes(3);
      hidden.mockRestore();
      state.mockRestore();
    });

    it('keeps the rows Show more added, and reads as many again', async () => {
      const all = ids(0, 60);
      vi.mocked(getContextInsights).mockImplementation(async ({ cursor, limit = 25 }) => {
        const from = Number(cursor ?? 0);
        const to = from + limit;
        return page({
          profiling: PENDING,
          conversations: all.slice(from, to),
          next_cursor: to < all.length ? `${to}` : null,
        });
      });
      show();
      await pass(0);
      for (const shown of [50, 60]) {
        fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
        await pass(0);
        expect(screen.getAllByRole('listitem')).toHaveLength(shown);
      }
      vi.mocked(getContextInsights).mockClear();
      await pass(PROFILING_RETRY_MS);
      expect(vi.mocked(getContextInsights).mock.calls.map(([options]) => options)).toEqual([
        expect.objectContaining({ limit: 50 }),
        expect.objectContaining({ cursor: '50', limit: 10 }),
      ]);
      expect(screen.getAllByRole('listitem')).toHaveLength(60);

      // Another ranking starts from its first page.
      fireEvent.click(screen.getByRole('combobox', { name: 'Sort by' }));
      fireEvent.click(
        within(screen.getByRole('listbox')).getByRole('option', { name: 'Largest context' }),
      );
      await pass(0);
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort: 'peak', limit: 25 }),
      );
      expect(screen.getAllByRole('listitem')).toHaveLength(25);
    });

    it('lets a slow Show more finish before asking again', async () => {
      vi.mocked(getContextInsights).mockResolvedValue(page({ profiling: PENDING }));
      show();
      await pass(0);
      const more = deferred<ContextInsightsPage>();
      vi.mocked(getContextInsights).mockReturnValueOnce(more.promise);
      fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
      await pass(PROFILING_RETRY_MS * 4);
      expect(getContextInsights).toHaveBeenCalledTimes(2);
      await act(async () => more.resolve(page({ conversations: [row('c')], next_cursor: null })));
      expect(screen.getByRole('link', { name: 'Conversation c' })).toBeInTheDocument();
      await pass(PROFILING_RETRY_MS);
      expect(getContextInsights).toHaveBeenCalledTimes(3);
    });
  });

  it('keeps the last visit’s rows and those of Show more while runs are still being read', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
    const pending = { pending_attempts: 9, pending_capped: false, complete: false };
    const all = Array.from({ length: 40 }, (_, index) => row(`${index}`));
    const part = (from: number, to: number) =>
      page({
        profiling: pending,
        conversations: all.slice(from, to),
        next_cursor: to < all.length ? `${to}` : null,
      });
    usageInsights.keep('alice', part(0, 25), 'all');
    const behind = deferred<ContextInsightsPage>();
    vi.mocked(getContextInsights)
      .mockReturnValueOnce(behind.promise)
      .mockImplementation(async ({ cursor, limit = 25 }) => {
        const from = Number(cursor ?? 0);
        return part(from, from + limit);
      });
    show();
    expect(screen.getAllByRole('listitem')).toHaveLength(25);
    // A retry joins the read still behind the rows, and sends no second one.
    await pass(PROFILING_RETRY_MS);
    expect(getContextInsights).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    await pass(0);
    expect(screen.getAllByRole('listitem')).toHaveLength(40);
    await act(async () => behind.resolve(part(0, 25)));
    expect(screen.getAllByRole('listitem')).toHaveLength(40);

    await pass(PROFILING_RETRY_MS);
    expect(getContextInsights).toHaveBeenLastCalledWith(expect.objectContaining({ limit: 40 }));
    expect(screen.getAllByRole('listitem')).toHaveLength(40);
  });

  it('reads another ranking and continues a list from its cursor', async () => {
    show();
    await screen.findByRole('link', { name: 'Conversation a' });
    vi.mocked(getContextInsights).mockResolvedValueOnce(
      page({ conversations: [row('c')], next_cursor: null }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByRole('link', { name: 'Conversation c' })).toBeInTheDocument();
    expect(getContextInsights).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: 'next-1', sort: 'recent' }),
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(3);
    fireEvent.click(screen.getByRole('combobox', { name: 'Sort by' }));
    fireEvent.click(
      within(screen.getByRole('listbox')).getByRole('option', { name: 'Largest context' }),
    );
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort: 'peak', range: 'all' }),
      ),
    );
  });

  it('keeps the rows of Show more when the first page is still being read behind them', async () => {
    usageInsights.keep('alice', page(), 'all');
    const first = deferred<ContextInsightsPage>();
    vi.mocked(getContextInsights).mockImplementation(({ cursor }) =>
      cursor
        ? Promise.resolve(page({ conversations: [row('c')], next_cursor: 'next-2' }))
        : first.promise,
    );
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByText('Conversation c')).toBeInTheDocument();
    await act(async () => first.resolve(page({ conversations: [row('new'), row('a')] })));
    expect(screen.getByText('Conversation c')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show more' })).toBeEnabled();
    // The next visit opens with the newer first page.
    expect(usageInsights.last('alice', 'all')?.conversations[0].thread_id).toBe('new');
  });

  it('reads the range it is given and has no range control of its own', async () => {
    const view = show('7d');
    await screen.findByRole('link', { name: 'Conversation a' });
    expect(screen.queryByRole('combobox', { name: 'Range' })).not.toBeInTheDocument();
    view.rerender(
      <LocaleProvider>
        <ContextInsights range="today" />
      </LocaleProvider>,
    );
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ range: 'today', sort: 'recent' }),
      ),
    );
  });

  it('answers in Chinese', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    show();
    expect(await screen.findByRole('heading', { name: '上下文洞察' })).toBeInTheDocument();
    expect(await screen.findByText('窗口 272K')).toBeInTheDocument();
    const note = screen.getByText(/^大小指单次模型请求的输入 token/);
    expect(note).toHaveTextContent('缓存命中是各 Agent 报告的输入 token 中读自缓存的比例');
    expect(note).not.toHaveTextContent(/费用|Gateway/);
  });
});
