// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentThreadStatsApi, RecordedContentApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { threadStats } from '@/test/responses';
import type { ThreadStatsStatus } from '../../conversation/useThreadStats';
import { TokenStats } from './TokenStats';

function makeStats(overrides: Partial<AgentThreadStatsApi> = {}): AgentThreadStatsApi {
  return threadStats({
    turns: 3,
    prompt_tokens: 5_800_000,
    input_tokens: 5_800_000,
    output_tokens: 89_700,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: 5_800_000,
    cache_hit_ratio: 0,
    output_tokens_per_second: 135,
    ...overrides,
  });
}

const UNREPORTED = threadStats({ turns: 3 });

const RECORDED: RecordedContentApi = {
  shares: [
    { key: 'user', tokens: 9_907, items: 2 },
    { key: 'tool_results', tokens: 49_493, items: 3 },
  ],
  total_tokens: 59_400,
  not_recorded: ['system_prompt'],
  turns: 3,
  truncated: false,
};

function show(
  stats: AgentThreadStatsApi | null,
  recorded: RecordedContentApi = RECORDED,
  status: ThreadStatsStatus = 'ready',
) {
  render(
    <LocaleProvider>
      <TokenStats recorded={recorded} stats={stats} status={status} />
    </LocaleProvider>,
  );
  return screen.getByRole('heading', { name: /Token stats|Token 统计/ }).closest('section')!;
}

/** The legend's row for a part: its label, count and share. */
function row(card: HTMLElement, label: string): string {
  return within(card).getByText(label).closest('li')!.textContent ?? '';
}

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe('TokenStats, reported', () => {
  it('states the conversation’s reported totals, rates and all, by default', () => {
    const card = show(makeStats());

    expect(within(card).getByRole('button', { name: 'Reported' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(card).getByText('5.9M')).toBeInTheDocument();
    expect(row(card, 'Input, not cached')).toContain('5.8M');
    expect(row(card, 'Output (with reasoning)')).toContain('89.7K');
    // A measured zero is a fact and is shown as one.
    expect(row(card, 'Cache read')).toContain('0');
    expect(within(card).getByText('Cache hit 0%')).toBeInTheDocument();
    expect(within(card).getByText('135 tok/s')).toBeInTheDocument();
    expect(within(card).getByText('As reported over 3 runs')).toBeInTheDocument();
  });

  it('splits the input by cache, the same numbers each turn’s usage line adds up', () => {
    const card = show(
      makeStats({
        input_tokens: 10_500,
        uncached_input_tokens: 1_000,
        cache_read_tokens: 9_000,
        cache_write_tokens: 500,
        cache_hit_ratio: 9_000 / 10_500,
      }),
    );

    expect(row(card, 'Input, not cached')).toContain('1K');
    expect(row(card, 'Cache read')).toContain('9K');
    expect(row(card, 'Cache write')).toContain('500');
    expect(within(card).getByText('Cache hit 86%')).toBeInTheDocument();
    const tip = (label: string) => within(card).getByText(label).closest('li')!.title;
    expect(tip('Input, not cached')).toMatch(/Input tokens elsewhere include both/);
    expect(tip('Cache read')).toMatch(/part of the input tokens, not added to them/);
    expect(tip('Cache write')).toMatch(/part of the input tokens, not added to them/);
  });

  it('falls back to the raw input when the server could not split it', () => {
    const card = show(makeStats({ uncached_input_tokens: null, cache_hit_ratio: null }));

    expect(row(card, 'Input')).toContain('5.8M');
    expect(within(card).getByText('Input').closest('li')!.title).toMatch(
      /do not say whether its input includes cache reads/,
    );
    expect(within(card).queryByText('Cache read')).not.toBeInTheDocument();
    expect(within(card).queryByText(/Cache hit/)).not.toBeInTheDocument();
  });

  it('never writes a cache hit above zero as 0%', () => {
    const card = show(makeStats({ cache_hit_ratio: 0.004 }));
    expect(within(card).getByText('Cache hit <1%')).toBeInTheDocument();
  });

  it('shows a measured zero speed instead of treating it as missing', () => {
    const card = show(makeStats({ output_tokens_per_second: 0 }));
    expect(within(card).getByText('0 tok/s')).toBeInTheDocument();
  });

  it('leaves the speed out when it was not measured', () => {
    const card = show(makeStats({ output_tokens_per_second: null }));
    expect(within(card).queryByText(/tok\/s/)).not.toBeInTheDocument();
  });

  it('says a count an agent did not report was not reported, never 0', () => {
    const card = show(makeStats({ output_tokens: null }));
    expect(row(card, 'Output (with reasoning)')).toContain('Not reported');
  });

  it('draws nothing for tokens a runtime does not report, and says so', () => {
    const card = show(UNREPORTED);

    expect(within(card).getByText('—')).toBeInTheDocument();
    expect(within(card).getByText(/does not report token counts/)).toBeInTheDocument();
    expect(within(card).queryByText(/Cache hit/)).not.toBeInTheDocument();
    expect(within(card).queryByText(/^0$/)).not.toBeInTheDocument();
  });

  it('singularizes a one-turn conversation', () => {
    const card = show(makeStats({ turns: 1 }));
    expect(within(card).getByText('As reported over 1 run')).toBeInTheDocument();
  });

  it('says the totals are loading before they are read, not that nothing was recorded', () => {
    const card = show(null, RECORDED, 'loading');
    expect(within(card).getByText('Loading context…')).toBeInTheDocument();
    expect(within(card).queryByText('Nothing recorded yet.')).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Estimated' }));
    expect(within(card).getByText('59.4K')).toBeInTheDocument();
  });

  it('says the totals could not be read when the read failed, not that nothing was recorded', () => {
    const card = show(null, RECORDED, 'failed');
    expect(
      within(card).getByText('Could not load the reported totals. Trying again shortly.'),
    ).toBeInTheDocument();
    expect(within(card).queryByText('Nothing recorded yet.')).not.toBeInTheDocument();
  });

  it('says nothing was recorded for a conversation the server has no totals for', () => {
    const card = show(null);
    expect(within(card).getByText('Nothing recorded yet.')).toBeInTheDocument();
  });
});

describe('TokenStats, estimated', () => {
  it('names the total an estimate, its counts in the reported counts’ format', () => {
    const card = show(makeStats());
    fireEvent.click(within(card).getByRole('button', { name: 'Estimated' }));

    expect(within(card).getByText('59.4K')).toBeInTheDocument();
    expect(row(card, 'User messages')).toContain('9.9K');
    expect(within(card).getByText('estimated')).toBeInTheDocument();
    expect(within(card).getByText('Estimated over 3 runs')).toBeInTheDocument();
  });

  it('says that the estimate is low where the platform cut a text', () => {
    const card = show(makeStats(), { ...RECORDED, turns: 1, truncated: true });
    fireEvent.click(within(card).getByRole('button', { name: 'Estimated' }));
    expect(within(card).getByText('Estimated over 1 run · estimate is low')).toBeInTheDocument();
  });
});

describe('TokenStats, read late', () => {
  const animate = HTMLElement.prototype.animate;
  /** What faded in, by the words in it. */
  let faded: string[] = [];

  const card = (stats: AgentThreadStatsApi | null, status: ThreadStatsStatus) => (
    <LocaleProvider>
      <TokenStats recorded={RECORDED} stats={stats} status={status} />
    </LocaleProvider>
  );

  beforeEach(() => {
    faded = [];
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    HTMLElement.prototype.animate = function (this: HTMLElement) {
      faded.push(this.textContent ?? '');
      return {} as Animation;
    };
  });
  afterEach(() => {
    HTMLElement.prototype.animate = animate;
    vi.unstubAllGlobals();
  });

  it('fades in the rates and the figures when the totals come', async () => {
    const view = render(card(null, 'loading'));
    await act(async () => view.rerender(card(makeStats(), 'ready')));
    // The rates stand on the total's line, so all of it comes as one.
    expect(faded).toHaveLength(1);
    expect(faded[0]).toMatch(/cache hit/i);
    expect(faded[0]).toMatch(/135/);
    expect(faded[0]).toContain('5.8M');

    await act(async () =>
      view.rerender(card(makeStats({ output_tokens_per_second: 140 }), 'ready')),
    );
    expect(faded).toHaveLength(1);
  });

  it('leaves the estimate on screen alone when the totals come after it was chosen', async () => {
    const view = render(card(null, 'loading'));
    fireEvent.click(screen.getByRole('button', { name: 'Estimated' }));
    expect(screen.getByText('59.4K')).toBeInTheDocument();
    await act(async () => view.rerender(card(makeStats(), 'ready')));
    expect(faded.filter((words) => words.includes('59.4K'))).toEqual([]);
  });
});

describe('TokenStats in Chinese', () => {
  it('states the reported totals in Chinese, numbers unchanged', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const card = show(UNREPORTED);

    expect(
      await within(card).findByText('此任务的 Agent 不报告 token 数，因此不显示。'),
    ).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '报告' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });
});

it('keeps the cache hit and the speed when nothing was recorded to estimate from', () => {
  const nothing = { ...RECORDED, shares: [], total_tokens: 0, turns: 0 };
  const card = show(makeStats({ cache_hit_ratio: 0.88 }), nothing);
  fireEvent.click(within(card).getByRole('button', { name: 'Estimated' }));
  expect(card).toHaveTextContent('Cache hit 88%');
  expect(card).toHaveTextContent('135 tok/s');
  expect(card).toHaveTextContent('—');
});
