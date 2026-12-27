// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import {
  getContextInsights,
  getOwnerContainers,
  getOwnerResources,
  getOwnerTokens,
  type ContextInsightsPage,
  type ConversationContext,
  type OwnerContainer,
  type OwnerContainerList,
  type OwnerResourceHistory,
  type OwnerTokenUsage,
  type UsageRange,
} from '@/lib/api/ownerUsage';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { STALLED_READ_MS } from '@/lib/usePoll';
import { held } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { fakePollTimers } from '@/test/pollTimers';

import { SEARCH_SETTLE_MS } from '@/lib/useSearchText';
import { CONTAINER_REFRESH_MS, UsageSections } from './UsageSections';

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getContextInsights: vi.fn(),
  getOwnerContainers: vi.fn(),
  getOwnerResources: vi.fn(),
  getOwnerTokens: vi.fn(),
}));

const WEEK = {
  preset: '7d' as const,
  since: '2026-10-09T00:00:00Z',
  until: '2026-10-15T12:00:00Z',
  bucket: 'day' as const,
  first_record_at: null,
};

function insights(overrides: Partial<ContextInsightsPage> = {}): ContextInsightsPage {
  return {
    period: WEEK,
    generated_at: '2026-10-15T12:00:00Z',
    summary: {
      conversations: 0,
      conversations_observed: 0,
      main_requests: 0,
      subagent_requests: 0,
      compactions: 0,
      peak_prompt_tokens: null,
      deleted_conversation_runs: 0,
      turns: 0,
    },
    profiling: { pending_attempts: 0, pending_capped: false, complete: true },
    conversations: [],
    next_cursor: null,
    activity: null,
    projects: null,
    composition: null,
    ...overrides,
  };
}

const GIB = 1024 ** 3;
const NOW = Date.parse('2026-10-15T12:00:00Z');

function box(overrides: Partial<OwnerContainer> = {}): OwnerContainer {
  return {
    id: 'asbx_one',
    state: 'running',
    repo: 'example-org/app',
    chats: [{ thread_id: 'athr_one', job_id: 'job-one', title: 'Fix login bug', archived: false }],
    chat_count: 1,
    cpu_limit_cores: 2,
    memory_limit_bytes: 4 * GIB,
    reading: {
      cpu_cores: 0.8,
      memory_bytes: 2 * GIB,
      sampled_at: '2026-10-15T11:59:00Z',
      stale: false,
    },
    created_at: '2026-10-15T08:00:00Z',
    last_activity_at: '2026-10-15T11:50:00Z',
    idle_deadline: '2026-10-15T12:18:00Z',
    ...overrides,
  };
}

function list(overrides: Partial<OwnerContainerList> = {}): OwnerContainerList {
  return {
    observed_at: '2026-10-15T12:00:00Z',
    counts: {
      starting: 0,
      running: 1,
      stopping: 0,
      stopped: 1,
      stored: 0,
      deleting: 0,
      unavailable: 0,
    },
    total_count: 2,
    current: { cpu_cores: 0.8, memory_bytes: 2 * GIB, measured: 1, unmeasured: 0 },
    containers: [
      box(),
      box({
        id: 'asbx_two',
        state: 'stopped',
        repo: 'example-org/api',
        chats: [
          { thread_id: 'athr_two', job_id: 'job-two', title: 'Refactor API', archived: true },
          { thread_id: 'athr_fork', job_id: 'job-fork', title: 'Fork', archived: false },
        ],
        chat_count: 2,
        reading: null,
        idle_deadline: null,
        last_activity_at: '2026-10-15T09:00:00Z',
      }),
    ],
    next_cursor: null,
    ...overrides,
  };
}

function aggregate(overrides: Partial<AdminUsageAggregate> = {}): AdminUsageAggregate {
  return {
    run_count: 3,
    totals: {
      tokens_in: 120_000,
      tokens_out: 30_000,
      cache_read: 0,
      cache_write: 0,
      reasoning: null,
    },
    unknown_rows: null,
    status_counts: { available: 3, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    ...overrides,
  };
}

function tokens(): OwnerTokenUsage {
  return {
    generated_at: '2026-10-15T12:00:00Z',
    summary: aggregate(),
    days: [
      {
        date: '2026-10-15',
        since: '2026-10-15T00:00:00Z',
        until: '2026-10-15T12:00:00Z',
        usage: aggregate(),
      },
    ],
    by_model: {
      group_count: 2,
      groups: [
        { key: 'glm-5.1', usage: aggregate() },
        { key: null, usage: aggregate({ totals: null, run_count: 1 }) },
      ],
      other: null,
    },
    since: WEEK.since,
    until: WEEK.until,
    period: WEEK,
  };
}

function resources(): OwnerResourceHistory {
  return {
    generated_at: '2026-10-15T12:00:00Z',
    totals: {
      running_seconds: 10 * 3600,
      measured_seconds: 4 * 3600,
      cpu_core_seconds: 2 * 3600,
      memory_byte_seconds: 3 * 3600 * GIB,
    },
    days: [
      {
        date: '2026-10-15',
        since: '2026-10-15T00:00:00Z',
        until: '2026-10-15T12:00:00Z',
        running_seconds: 10 * 3600,
        measured_seconds: 4 * 3600,
        cpu_core_seconds: 2 * 3600,
        memory_byte_seconds: 3 * 3600 * GIB,
      },
    ],
    since: WEEK.since,
    until: WEEK.until,
    period: WEEK,
  };
}

async function tile(label: string): Promise<string> {
  const name = await screen.findByText(label, { selector: 'dt' });
  return name.parentElement!.querySelector('dd')!.textContent ?? '';
}

function section() {
  return render(
    <SiteConfigProvider config={NEUTRAL_SITE_CONFIG}>
      <LocaleProvider>
        <UsageSections />
      </LocaleProvider>
    </SiteConfigProvider>,
  );
}

/** Opens the (i) beside History, which says what its figures cover. */
function aboutHistory() {
  fireEvent.click(screen.getByRole('button', { name: 'About History' }));
  return screen.getByRole('dialog', { name: 'About History' });
}

beforeEach(() => {
  vi.spyOn(Date, 'now').mockReturnValue(NOW);
  vi.mocked(getOwnerContainers).mockResolvedValue(list());
  vi.mocked(getOwnerTokens).mockResolvedValue(tokens());
  vi.mocked(getOwnerResources).mockResolvedValue(resources());
  vi.mocked(getContextInsights).mockResolvedValue(insights());
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.resetAllMocks();
  window.localStorage.clear();
});

describe('UsageSections', () => {
  it('counts and links the owner’s containers, and shows the period’s usage, leaving cost to the provider', async () => {
    section();
    await screen.findByText('Fix login bug');
    expect(screen.getByText('1 running · 1 stopped')).toBeInTheDocument();
    expect(await tile('CPU now')).toBe('0.8 cores');
    expect(await tile('Memory now')).toBe('2 GB');
    expect(screen.getByText('CPU 0.8 / 2 cores · Memory 2 GB / 4 GB')).toBeInTheDocument();
    expect(screen.getByText('Stops when idle in 18 minutes')).toBeInTheDocument();

    const link = await screen.findByRole('link', { name: 'Refactor API' });
    expect(link).toHaveAttribute('href', '/job-two');
    const row = link.closest('li')!;
    expect(within(row).getByText('Archived')).toBeInTheDocument();
    expect(within(row).getByText('+1 more')).toBeInTheDocument();
    expect(within(row).getByText('Limit 2 cores · 4 GB')).toBeInTheDocument();
    expect(within(row).getByText('Last used 3 hours ago')).toBeInTheDocument();

    await waitFor(async () => expect(await tile('Model cost')).toBe('Your provider'));
    expect(screen.queryByText(/\$/)).toBeNull();
    const about = aboutHistory();
    expect(about).toHaveTextContent('so your provider may bill more');
    expect(about).toHaveTextContent('Days start at 00:00 UTC');
    expect(screen.queryByText(/daily limit/)).toBeNull();
    expect(await tile('Tokens')).toBe('150K');
    expect(screen.getByText('120K in · 30K out')).toBeInTheDocument();
    expect(await tile('Container running time')).toBe('10 h');
    expect(await tile('CPU')).toBe('2 core-hours');
    expect(await tile('Memory')).toBe('3 GB-hours');
    expect(
      screen.getByText(
        'CPU and memory cover 4 h of 10 h running time; measurement began recently.',
      ),
    ).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'By model' });
    expect(within(table).getByText('glm-5.1')).toBeInTheDocument();
    expect(within(table).getByText('Unknown model')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Daily limit/ })).toBeNull();
  });

  it('keeps every shown container when a refresh reads past one page', async () => {
    // One page holds at most 100 containers; this owner has 101 and has shown
    // all of them.
    let read = 'repo';
    vi.mocked(getOwnerContainers).mockImplementation(async ({ cursor, limit = 50 } = {}) => {
      const start = cursor ? Number(cursor) : 0;
      const end = Math.min(101, start + Math.min(limit, 100));
      return list({
        total_count: 101,
        containers: Array.from({ length: end - start }, (_, offset) =>
          box({ id: `asbx_${start + offset}`, chats: [], repo: `${read}-${start + offset}` }),
        ),
        next_cursor: end < 101 ? String(end) : null,
      });
    });
    fakePollTimers();
    section();
    fireEvent.click(await screen.findByRole('button', { name: 'Show 51 more' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Show 1 more' }));
    await screen.findByText('repo-100');

    read = 'fresh';
    await act(async () => {
      vi.advanceTimersByTime(CONTAINER_REFRESH_MS);
    });
    await screen.findByText('fresh-0');
    expect(screen.getAllByRole('listitem')).toHaveLength(101);
    expect(screen.getByText('fresh-100')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Show/ })).not.toBeInTheDocument();
  });

  it('does not drop the rows of a slow Show more for a refresh that falls due meanwhile', async () => {
    const more = held<OwnerContainerList>();
    vi.mocked(getOwnerContainers).mockImplementation(async ({ cursor } = {}) =>
      cursor
        ? more.promise
        : list({ total_count: 2, containers: [box({ chats: [], repo: 'one' })], next_cursor: '1' }),
    );
    fakePollTimers();
    section();
    fireEvent.click(await screen.findByRole('button', { name: 'Show 1 more' }));
    await act(async () => vi.advanceTimersByTimeAsync(CONTAINER_REFRESH_MS));
    await act(async () =>
      more.resolve(
        list({ total_count: 2, containers: [box({ id: 'asbx_2', chats: [], repo: 'two' })] }),
      ),
    );
    expect(screen.getByText('two')).toBeInTheDocument();
  });

  it('goes on refreshing after a Show more that never answers, and offers it again', async () => {
    const rows = (repo: string) =>
      list({ total_count: 2, containers: [box({ chats: [], repo })], next_cursor: '1' });
    const more = [held<OwnerContainerList>(), held<OwnerContainerList>()];
    let sent = 0;
    let first = rows('one');
    vi.mocked(getOwnerContainers).mockImplementation(async ({ cursor } = {}) =>
      cursor ? more[sent++].promise : first,
    );
    fakePollTimers();
    section();
    fireEvent.click(await screen.findByRole('button', { name: 'Show 1 more' }));
    first = rows('newer');
    await act(async () => vi.advanceTimersByTimeAsync(STALLED_READ_MS + CONTAINER_REFRESH_MS));
    expect(screen.getByText('newer')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Show 1 more' }));
    expect(sent).toBe(2);
    const answer = (repo: string) => list({ containers: [box({ id: repo, chats: [], repo })] });
    // The late answer changes neither the rows nor the button, which waits for the second.
    await act(async () => more[0].resolve(answer('late')));
    expect(screen.queryByText('late')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Loading…' })).toBeInTheDocument();
    await act(async () => more[1].resolve(answer('two')));
    expect(screen.getByText('newer')).toBeInTheDocument();
    expect(screen.getByText('two')).toBeInTheDocument();
  });

  it('reads a cache hit rate or reasoning it cannot know as a dash, not zero', async () => {
    const usage = tokens();
    usage.summary.unknown_rows = {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 2,
      cache_write: 0,
      reasoning: 0,
    };
    vi.mocked(getOwnerTokens).mockResolvedValue(usage);
    section();
    await waitFor(async () => expect(await tile('Model cost')).toBe('Your provider'));
    expect(await tile('Cache hit rate')).toBe('—');
    expect(await tile('Reasoning tokens')).toBe('—');
  });

  it('says when reasoning is only partly reported, still as a part of output', async () => {
    const usage = tokens();
    usage.summary.totals = { ...usage.summary.totals!, reasoning: 5_000 };
    usage.summary.unknown_rows = {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 0,
      reasoning: 3,
    };
    vi.mocked(getOwnerTokens).mockResolvedValue(usage);
    section();
    await waitFor(async () => expect(await tile('Reasoning tokens')).toBe('5,000'));
    expect(screen.getByText('Some calls missing')).toBeInTheDocument();
    expect(aboutHistory()).toHaveTextContent('reasoning tokens are part of output tokens');
    expect(await tile('Tokens')).toBe('150K');
  });

  it('names the range it shows in UTC days, and all time from its first record', async () => {
    const all = {
      ...WEEK,
      preset: 'all' as const,
      since: '2024-03-09T00:00:00Z',
      bucket: 'week' as const,
      first_record_at: '2024-03-09T17:30:00Z',
    };
    vi.mocked(getOwnerTokens).mockResolvedValue({ ...tokens(), period: all });
    vi.mocked(getOwnerResources).mockResolvedValue({ ...resources(), period: all });
    section();
    await screen.findByRole('region', { name: 'History' });
    await waitFor(async () => expect(await tile('Tokens')).toBe('150K'));
    expect(aboutHistory()).toHaveTextContent(
      'Everything since Mar 9, 2024, the first UTC day with a run or container. One bar per week, Monday to Sunday.',
    );
  });

  it.each([
    ['usage_response_too_large', 422, 'This usage is too large to send. Choose a shorter range.'],
    ['something_new', 400, 'Could not load usage.'],
  ])('words a %s refusal itself, never the server’s prose', async (code, status, words) => {
    const { APIError } = await import('@/lib/utils/errors');
    vi.mocked(getOwnerTokens).mockRejectedValue(new APIError(code, 'Server prose.', status));
    section();
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(screen.queryByText('Server prose.')).not.toBeInTheDocument();
  });

  it('keeps container history when model usage cannot be read', async () => {
    vi.mocked(getOwnerTokens).mockRejectedValue(new Error('Too many runs to sum.'));
    section();
    expect(await screen.findByText('Could not load usage.')).toBeInTheDocument();
    await waitFor(async () => expect(await tile('Container running time')).toBe('10 h'));
    vi.mocked(getOwnerTokens).mockResolvedValue(tokens());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(async () => expect(await tile('Model cost')).toBe('Your provider'));
  });

  it('reads everything at once, and draws history under the containers once they have their length', async () => {
    const containers = held<OwnerContainerList>();
    vi.mocked(getOwnerContainers).mockReturnValue(containers.promise);
    section();

    expect(getOwnerTokens).toHaveBeenCalledTimes(1);
    expect(getOwnerResources).toHaveBeenCalledTimes(1);
    expect(getContextInsights).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('status')).toHaveTextContent('Loading usage…');
    expect(await tile('Tokens')).toBe('150K');
    expect(screen.queryByRole('region', { name: 'History' })).not.toBeInTheDocument();
    expect(screen.queryByText(/no containers yet/)).not.toBeInTheDocument();

    containers.resolve(list());
    expect(await screen.findByRole('region', { name: 'History' })).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: 'Context insights' })).toBeInTheDocument();
    expect(screen.queryByText('Loading usage…')).not.toBeInTheDocument();
  });

  it('draws history when the containers cannot be read', async () => {
    vi.mocked(getOwnerContainers).mockRejectedValue(new Error('offline'));
    section();
    expect(await screen.findByRole('region', { name: 'History' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Containers' })).toHaveTextContent(
      'Could not load usage.',
    );
  });

  it('keeps the chart’s place until both halves of the history are read', async () => {
    const resourcesRead = held<OwnerResourceHistory>();
    vi.mocked(getOwnerResources).mockReturnValue(resourcesRead.promise);
    section();
    await waitFor(async () => expect(await tile('Tokens')).toBe('150K'));
    const chart = await screen.findByRole('region', { name: 'Tokens by day' });
    expect(chart).toHaveAttribute('aria-busy', 'true');
    // Not read yet, so not said to be missing.
    expect(chart).not.toHaveTextContent('not recorded');
    fireEvent.click(within(chart).getByRole('button', { name: 'Running hours' }));

    resourcesRead.resolve(resources());
    await waitFor(() => expect(chart).toHaveAttribute('aria-busy', 'false'));
    // The measure chosen meanwhile is the one drawn.
    expect(chart).toHaveAccessibleName('Running hours by day');
    expect(chart).toHaveTextContent('(today so far) · 10');
  });

  it('answers in Chinese', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    section();
    expect(await screen.findByRole('heading', { name: '容器' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '历史用量' })).toBeInTheDocument();
    expect(await screen.findByText('1 个运行中 · 1 个已停止')).toBeInTheDocument();
    expect(screen.getByText('最后使用：3小时前')).toBeInTheDocument();
    expect(await screen.findByText('由服务商计费')).toBeInTheDocument();
    expect(await tile('缓存命中率')).toBe('0%');
    expect(await tile('推理 Token')).toBe('—');
    expect(screen.getByText('仅 Codex 上报')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关于历史用量' }));
    const about = screen.getByRole('dialog', { name: '关于历史用量' });
    expect(about).toHaveTextContent('每天从 UTC 零点开始算');
    // Attributable reports only, and the provider may bill more.
    expect(about).toHaveTextContent(/部分 Codex 子 agent 的调用.*不计入/);
  });
});

function conversation(overrides: Partial<ConversationContext> = {}): ConversationContext {
  return {
    thread_id: 'athr_ctx',
    title: 'Long refactor',
    repo: 'example-org/app',
    archived: false,
    latest_job_id: 'job-ctx',
    turns: 4,
    last_turn_at: '2026-10-15T09:00:00Z',
    runtimes: ['codex'],
    models: ['glm-5.1'],
    attempts: 4,
    attempts_profiled: 4,
    main_requests: 12,
    subagent_requests: 0,
    peak_prompt_tokens: 90_000,
    latest_prompt_tokens: 30_000,
    context_window: 200_000,
    compactions: 1,
    usage: aggregate({
      totals: {
        tokens_in: 80_000,
        tokens_out: 4_000,
        cache_read: 60_000,
        cache_write: 0,
        reasoning: null,
      },
    }),
    composition: null,
    ...overrides,
  };
}

function richInsights(period: UsageRange = WEEK): ContextInsightsPage {
  return insights({
    period,
    summary: {
      ...insights().summary,
      conversations: 1,
      conversations_observed: 1,
      main_requests: 12,
      compactions: 1,
      peak_prompt_tokens: 90_000,
    },
    conversations: [conversation()],
    activity: [
      {
        day: '2026-10-14',
        turns: 4,
        conversations: 1,
        main_requests: 12,
        compactions: 1,
        peak_prompt_tokens: 90_000,
        prompt_tokens: 412_800,
      },
    ],
    composition: {
      recorded: {
        categories: [
          { key: 'turn_prompts', tokens: 1_000 },
          { key: 'tool_results', tokens: 3_000 },
        ],
        total_tokens: 4_000,
        turns: 4,
        turns_profiled: 4,
        turns_truncated: 0,
      },
    },
  });
}

async function chooseRange(name: string) {
  fireEvent.click(screen.getByRole('combobox', { name: 'Range' }));
  fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name }));
}

describe('UsageSections: one range for History and Context insights', () => {
  beforeEach(() => {
    vi.mocked(getContextInsights).mockImplementation(async ({ range }) =>
      richInsights({ ...WEEK, preset: range }),
    );
  });

  it('has exactly one range control, offering today, 7 days, 30 days and all time, beside the History label, below the live containers and above the insights', async () => {
    section();
    await screen.findByRole('link', { name: 'Long refactor' });
    const controls = screen.getAllByRole('combobox', { name: 'Range' });
    expect(controls).toHaveLength(1);
    const [control] = controls;
    expect(control).toHaveTextContent('Last 7 days');
    const group = screen.getByRole('group', { name: 'Range for History and Context insights' });
    expect(group).toContainElement(control);
    const containers = screen.getByRole('region', { name: 'Containers' });
    const history = screen.getByRole('region', { name: 'History' });
    const insightsCard = screen.getByRole('region', { name: 'Context insights' });
    expect(history).toContainElement(group);
    expect(aboutHistory()).toHaveTextContent(
      'The range also applies to Context insights. Containers are live.',
    );
    for (const card of [containers, insightsCard]) {
      expect(card).not.toContainElement(control);
    }
    const follows = (a: Element, b: Element) =>
      Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(follows(containers, group)).toBe(true);
    expect(follows(group, within(history).getByRole('table', { name: 'By model' }))).toBe(true);
    expect(follows(history, insightsCard)).toBe(true);
    expect(within(insightsCard).getByRole('combobox', { name: 'Sort by' })).toBeInTheDocument();
    expect(getOwnerContainers).toHaveBeenCalledWith({ limit: 50 });
    fireEvent.click(control);
    const options = within(screen.getByRole('listbox')).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      'Today',
      'Last 7 days',
      'Last 30 days',
      'All time',
    ]);
  });

  it.each([['All time', 'all']] as const)(
    'reads History and Context insights for %s together',
    async (name, range) => {
      section();
      await screen.findByRole('link', { name: 'Long refactor' });
      expect(getOwnerTokens).toHaveBeenLastCalledWith('7d', expect.anything());
      expect(getOwnerResources).toHaveBeenLastCalledWith('7d', expect.anything());
      expect(getContextInsights).toHaveBeenLastCalledWith(expect.objectContaining({ range: '7d' }));
      const containerReads = vi.mocked(getOwnerContainers).mock.calls.length;

      await chooseRange(name);
      await waitFor(() =>
        expect(getOwnerTokens).toHaveBeenLastCalledWith(range, expect.anything()),
      );
      expect(getOwnerResources).toHaveBeenLastCalledWith(range, expect.anything());
      await waitFor(() =>
        expect(getContextInsights).toHaveBeenLastCalledWith(
          expect.objectContaining({ range, sort: 'recent' }),
        ),
      );
      expect(screen.getByRole('combobox', { name: 'Range' })).toHaveTextContent(name);
      expect(getOwnerContainers).toHaveBeenCalledTimes(containerReads);
    },
  );

  it('drops a day picked from the heatmap when the range changes, without a stale read', async () => {
    section();
    const day = await screen.findByRole('button', {
      name: '2026-10-14: input tokens 412.8K · requests 12 · runs 4 · tasks 1 · compactions 1',
    });
    fireEvent.click(day);
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({
          range: '7d',
          filters: expect.objectContaining({ day: '2026-10-14' }),
        }),
      ),
    );
    expect(getOwnerTokens).toHaveBeenCalledTimes(1);

    await chooseRange('Last 30 days');
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ range: '30d', filters: expect.objectContaining({ day: null }) }),
      ),
    );
    // No read ever paired the new range with the old day.
    const thirty = vi
      .mocked(getContextInsights)
      .mock.calls.filter(([options]) => options.range === '30d');
    expect(thirty.length).toBeGreaterThan(0);
    for (const [options] of thirty) expect(options.filters?.day).toBeNull();
    expect(screen.queryByRole('button', { name: 'Show every day' })).not.toBeInTheDocument();
    const again = await screen.findByRole('button', {
      name: '2026-10-14: input tokens 412.8K · requests 12 · runs 4 · tasks 1 · compactions 1',
    });
    expect(again).toHaveAttribute('aria-pressed', 'false');
  });

  it('keeps search and sorting to the insights and out of the History reads', async () => {
    section();
    await screen.findByRole('link', { name: 'Long refactor' });
    const historyReads = vi.mocked(getOwnerTokens).mock.calls.length;
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search tasks' }), {
      target: { value: 'refactor' },
    });
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_SETTLE_MS);
    });
    vi.useRealTimers();
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ filters: expect.objectContaining({ q: 'refactor' }) }),
      ),
    );
    fireEvent.click(screen.getByRole('combobox', { name: 'Sort by' }));
    fireEvent.click(
      within(screen.getByRole('listbox')).getByRole('option', { name: 'Largest context' }),
    );
    await waitFor(() =>
      expect(getContextInsights).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort: 'peak', range: '7d' }),
      ),
    );
    expect(getOwnerTokens).toHaveBeenCalledTimes(historyReads);
    expect(getOwnerResources).toHaveBeenCalledTimes(historyReads);
    expect(screen.getByRole('combobox', { name: 'Range' })).toHaveTextContent('Last 7 days');
  });

  it('keeps the whole History beside a context-only Context insights', async () => {
    const usage = tokens();
    usage.summary.totals = { ...usage.summary.totals!, cache_read: 36_000, reasoning: 5_000 };
    vi.mocked(getOwnerTokens).mockResolvedValue(usage);
    section();
    const history = await screen.findByRole('region', { name: 'History' });
    await waitFor(async () => expect(await tile('Model cost')).toBe('Your provider'));
    expect(await tile('Tokens')).toBe('150K');
    expect(await tile('Cache hit rate')).toBe('30%');
    expect(screen.getByText('36K of 120K input from cache')).toBeInTheDocument();
    expect(await tile('Reasoning tokens')).toBe('5,000');
    expect(await tile('Container running time')).toBe('10 h');
    expect(await tile('CPU')).toBe('2 core-hours');
    expect(await tile('Memory')).toBe('3 GB-hours');
    expect(
      within(history).getByText(
        'CPU and memory cover 4 h of 10 h running time; measurement began recently.',
      ),
    ).toBeInTheDocument();
    const metric = within(history).getByRole('group', { name: 'Chart' });
    const running = within(metric).getByRole('button', { name: 'Running hours' });
    fireEvent.click(running);
    expect(running).toHaveAttribute('aria-pressed', 'true');
    expect(within(history).getByRole('table', { name: 'By model' })).toBeInTheDocument();

    const insightsCard = screen.getByRole('region', { name: 'Context insights' });
    expect(within(insightsCard).getByText('Compactions', { selector: 'dt' })).toBeInTheDocument();
    expect(
      within(insightsCard).getByText('Largest request', { selector: 'dt' }),
    ).toBeInTheDocument();
    const composition = within(insightsCard).getByRole('region', { name: 'Composition' });
    expect(within(composition).getByText('4,000 tokens recorded')).toBeInTheDocument();
    expect(within(composition).getAllByRole('img')).toHaveLength(1);
    for (const text of [
      /providers reported \(exact\)/,
      /^Input 80K/,
      'Not from cache',
      'Cache read',
      'Cache write',
      'Cache hit rate',
      'Model cost',
    ]) {
      expect(within(insightsCard).queryByText(text)).not.toBeInTheDocument();
    }
    const link = within(insightsCard).getByRole('link', { name: 'Long refactor' });
    expect(link).toHaveAttribute('href', '/job-ctx?view=context');
    const item = link.closest('li')!;
    expect(within(item).getByText('75%')).toBeInTheDocument();
    expect(within(item).getByText('90K · 30K')).toBeInTheDocument();
  });
});

describe('UsageSections through a change of language', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  function switchable() {
    return render(
      <SiteConfigProvider config={NEUTRAL_SITE_CONFIG}>
        <LocaleProvider>
          <LanguageMenu />
          <UsageSections />
        </LocaleProvider>
      </SiteConfigProvider>,
    );
  }

  function readsSoFar() {
    return [getOwnerContainers, getOwnerTokens, getOwnerResources, getContextInsights].map(
      (read) => vi.mocked(read).mock.calls.length,
    );
  }

  it('changes language in place, without reading anything again', async () => {
    switchable();
    await screen.findByText('Fix login bug');
    await screen.findByText('glm-5.1');
    expect(await screen.findByText('No task has runs in this range.')).toBeVisible();
    expect(readsSoFar()).toEqual([1, 1, 1, 1]);

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(readsSoFar()).toEqual([1, 1, 1, 1]);
    expect(screen.getByRole('heading', { name: '容器' })).toBeInTheDocument();
    expect(screen.getByText('这个范围内没有任务。')).toBeVisible();
    expect(screen.getByText('glm-5.1')).toBeVisible();
  });

  it('keeps each failed read on screen through a change of language, in its words', async () => {
    const { APIError } = await import('@/lib/utils/errors');
    vi.mocked(getOwnerContainers).mockRejectedValue(new Error('offline'));
    vi.mocked(getOwnerTokens).mockRejectedValue(
      new APIError('usage_query_too_large', 'Server prose.', 422),
    );
    vi.mocked(getContextInsights).mockRejectedValue(new APIError('something_new', 'Prose.', 503));
    switchable();
    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(3));
    expect(screen.getAllByRole('alert').map((alert) => alert.textContent)).toEqual([
      'Could not load usage.Retry',
      'This usage is too large to sum. Choose a shorter range.Retry',
      'Usage could not be read right now. Try again.Retry',
    ]);

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(readsSoFar()).toEqual([1, 1, 1, 1]);
    expect(screen.getAllByRole('alert').map((alert) => alert.textContent)).toEqual([
      '无法加载用量。重试',
      '这段用量太大，无法汇总。请选择更短的范围。重试',
      '暂时无法读取用量，请重试。重试',
    ]);
  });
});
