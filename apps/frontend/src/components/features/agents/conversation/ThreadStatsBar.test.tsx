// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentThreadStats, type AgentThreadStatsApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import {
  reportJobStreamClosed,
  reportJobStreamEvent,
  reportJobStreamOpened,
} from '@/lib/api/agents/streamActivity';

import {
  STATS_FALLBACK_POLL_MS,
  STATS_REFRESH_WINDOW_MS,
  STATS_SETTLE_MS,
  ThreadStatsBar,
  formatCount,
  nextReadDelay,
  statSegments,
} from './ThreadStatsBar';
import type { AgentJob } from '../types';

vi.mock('@/lib/api/agents', () => ({
  getAgentThreadStats: vi.fn(),
}));

// The bar's words as an English reader sees them.
const t: Translator = (key, vars) => translate('en', key, vars);

function makeStats(overrides: Partial<AgentThreadStatsApi> = {}): AgentThreadStatsApi {
  return {
    thread_id: 'athr_1',
    turns: 3,
    tool_calls: 56,
    failed_tool_calls: 0,
    wall_seconds: 798,
    model_seconds: 778,
    tool_seconds: 19.7,
    // 85 s of sandbox and CLI startup plus a whole first block: never TTFT.
    first_output_seconds: 96,
    input_tokens: 5_800_000,
    output_tokens: 89_700,
    cache_read_tokens: 0,
    cache_hit_ratio: 0,
    output_tokens_per_second: 135,
    tokens_source: 'runtime',
    timing_source: 'message_events',
    ...overrides,
  };
}

function makeJob(): AgentJob {
  return { id: 'ajob_1', state: 'done' } as AgentJob;
}

describe('statSegments', () => {
  it('states the whole conversation when every measure is available', () => {
    const text = statSegments(makeStats(), t)
      .map((segment) => segment.text)
      .join(' | ');

    expect(text).toBe(
      '3 turns · 56 tool calls | Model 12m 58s · Tools 19.7s | ' +
        '135 tok/s | Cache hit 0% | Input 5.8M tok · Output 89.7k tok',
    );
  });

  it('shows a measured zero instead of treating it as missing', () => {
    const speed = statSegments(makeStats({ output_tokens_per_second: 0 }), t).find(
      (segment) => segment.key === 'speed',
    );
    expect(speed?.text).toBe('0 tok/s');
  });

  it('renders a dash for tokens a runtime does not report, never a zero', () => {
    const segments = statSegments(
      makeStats({
        input_tokens: null,
        output_tokens: null,
        cache_read_tokens: null,
        cache_hit_ratio: null,
        output_tokens_per_second: null,
        tokens_source: 'unavailable',
      }),
      t,
    );
    const tokens = segments.find((segment) => segment.key === 'tokens');

    expect(tokens?.text).toBe('Tokens —');
    expect(tokens?.title).toMatch(/does not report token counts/);
    // A zero cache-hit rate is a fact; an absent one is not, so the segment
    // is gone rather than showing 0%.
    expect(segments.some((segment) => segment.key === 'cache')).toBe(false);
  });

  it('singularizes a one-turn thread', () => {
    const segments = statSegments(makeStats({ turns: 1, tool_calls: 1 }), t);

    expect(segments[0].text).toBe('1 turn · 1 tool call');
  });

  it('says how many tool calls failed when any did', () => {
    const segments = statSegments(makeStats({ failed_tool_calls: 2 }), t);

    expect(segments[0].title).toBe('2 tool calls returned an error.');
  });

  it('labels the time split as derived from message arrival', () => {
    const segments = statSegments(makeStats(), t);

    expect(segments.find((segment) => segment.key === 'time')?.title).toMatch(
      /includes the model’s thinking before the tool ran/,
    );
  });

  it('omits the speed segment when neither number exists', () => {
    const segments = statSegments(makeStats({ output_tokens_per_second: null }), t);

    expect(segments.some((segment) => segment.key === 'speed')).toBe(false);
  });
});

describe('nextReadDelay', () => {
  const quiet = { now: 100_000, lastRead: 0, owed: false, downSince: null };

  it('waits for something to happen while the stream is open and nothing is owed', () => {
    expect(nextReadDelay(quiet)).toBeNull();
  });

  it('reads an event after a quiet spell once its burst has settled', () => {
    expect(nextReadDelay({ ...quiet, owed: true })).toBe(STATS_SETTLE_MS);
  });

  it('holds an event inside the window that the last read opened', () => {
    expect(nextReadDelay({ ...quiet, now: 4_000, owed: true })).toBe(
      STATS_REFRESH_WINDOW_MS - 4_000,
    );
  });

  it('reads on the slow clock from the last read or the drop, whichever is later', () => {
    expect(nextReadDelay({ ...quiet, now: 10_000, downSince: 5_000 })).toBe(
      STATS_FALLBACK_POLL_MS - 5_000,
    );
    expect(nextReadDelay({ ...quiet, now: 10_000, lastRead: 8_000, downSince: 5_000 })).toBe(
      STATS_FALLBACK_POLL_MS - 2_000,
    );
  });

  it('takes the earlier of an owed read and the slow clock', () => {
    expect(nextReadDelay({ ...quiet, now: 0, owed: true, downSince: 0 })).toBe(
      STATS_REFRESH_WINDOW_MS,
    );
  });
});

describe('ThreadStatsBar live totals', () => {
  const running = { id: 'ajob_1', state: 'running' } as AgentJob;
  const openStreams: string[] = [];
  let hidden = false;

  async function tick(ms = 0) {
    await act(() => vi.advanceTimersByTimeAsync(ms));
  }

  /** The turn's event stream opening, as `streamAgentJob` reports it. */
  function openStream(jobId = 'ajob_1') {
    openStreams.push(jobId);
    reportJobStreamOpened(jobId);
  }

  function closeStream(jobId = 'ajob_1') {
    const index = openStreams.lastIndexOf(jobId);
    if (index >= 0) openStreams.splice(index, 1);
    reportJobStreamClosed(jobId);
  }

  async function deliver(count = 1, jobId = 'ajob_1') {
    await act(async () => {
      for (let index = 0; index < count; index += 1) reportJobStreamEvent(jobId);
    });
  }

  async function setHidden(next: boolean) {
    hidden = next;
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
  }

  /** When each read began, in ms of fake time. */
  function readTimes(stats = makeStats()): number[] {
    const times: number[] = [];
    vi.mocked(getAgentThreadStats).mockImplementation(async () => {
      times.push(Date.now());
      return stats;
    });
    return times;
  }

  beforeEach(() => {
    vi.useFakeTimers({ now: 0 });
    hidden = false;
    vi.mocked(getAgentThreadStats).mockReset();
    vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  });

  afterEach(() => {
    cleanup();
    for (const jobId of openStreams.splice(0)) reportJobStreamClosed(jobId);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('makes no request while the running turn’s stream is open and quiet', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    openStream();
    render(<ThreadStatsBar job={running} />);

    await tick(10 * 60_000);

    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('reads once a window, no more and no less, while events keep arriving', async () => {
    const times = readTimes();
    openStream();
    render(<ThreadStatsBar job={running} />);
    await tick();
    // A steady flow: two events a second for a minute.
    const flow = setInterval(() => reportJobStreamEvent('ajob_1'), 500);

    await tick(60_000);
    clearInterval(flow);

    // Throttled, not debounced: the flow never pauses, and it is still shown
    // every window rather than once it stops.
    expect(times).toEqual([0, 15_000, 30_000, 45_000, 60_000]);
  });

  it('shows a burst after a quiet spell with one read, once the burst has settled', async () => {
    const times = readTimes();
    openStream();
    render(<ThreadStatsBar job={running} />);
    await tick(2 * STATS_REFRESH_WINDOW_MS);

    await deliver(4);
    await tick(STATS_SETTLE_MS - 1);
    expect(times).toHaveLength(1);
    await tick(1);
    expect(times).toEqual([0, 2 * STATS_REFRESH_WINDOW_MS + STATS_SETTLE_MS]);

    await tick(10 * STATS_REFRESH_WINDOW_MS);
    expect(times).toHaveLength(2);
  });

  it('reads only for events of the turn it shows', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    openStream();
    openStream('ajob_2');
    render(<ThreadStatsBar job={running} />);
    await tick();

    await deliver(5, 'ajob_2');
    await tick(4 * STATS_REFRESH_WINDOW_MS);

    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);
  });

  it('reads the final totals the moment the turn ends, without waiting for the window', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
      .mockResolvedValue(makeStats({ tool_calls: 16 }));
    openStream();
    const { rerender } = render(<ThreadStatsBar job={running} />);
    await tick();
    await deliver();
    await tick(STATS_SETTLE_MS + 1_000);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    // `job_finished` ends the stream just before the reload reports the end.
    closeStream();
    rerender(<ThreadStatsBar job={{ ...running, state: 'done' }} />);
    await tick();

    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
    await tick(10 * 60_000);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
  });

  it('falls back to a slow clock while the stream is down, until it delivers again', async () => {
    const times = readTimes();
    // The turn's stream is not open yet: its history is still being read, or
    // it cannot connect.
    render(<ThreadStatsBar job={running} />);
    await tick(STATS_FALLBACK_POLL_MS - 1);
    expect(times).toEqual([0]);
    await tick(1);
    await tick(STATS_FALLBACK_POLL_MS);
    expect(times).toEqual([0, STATS_FALLBACK_POLL_MS, 2 * STATS_FALLBACK_POLL_MS]);

    // It opens. What was stored before it opened comes in no event it will
    // deliver, so one read catches up; after that it is quiet, and so is the bar.
    openStream();
    await tick(10 * 60_000);
    expect(times).toEqual([
      0,
      STATS_FALLBACK_POLL_MS,
      2 * STATS_FALLBACK_POLL_MS,
      2 * STATS_FALLBACK_POLL_MS + STATS_REFRESH_WINDOW_MS,
    ]);

    // It drops. The clock resumes, counted from the drop.
    const dropped = Date.now();
    closeStream();
    await tick(STATS_FALLBACK_POLL_MS);
    expect(times.at(-1)).toBe(dropped + STATS_FALLBACK_POLL_MS);
    expect(times).toHaveLength(5);
  });

  it('catches up once when a dropped stream reconnects', async () => {
    const times = readTimes();
    openStream();
    render(<ThreadStatsBar job={running} />);
    await tick(STATS_REFRESH_WINDOW_MS);

    closeStream();
    await tick(5_000);
    openStream();
    await tick(10 * STATS_REFRESH_WINDOW_MS);

    expect(times).toEqual([0, STATS_REFRESH_WINDOW_MS + 5_000 + STATS_SETTLE_MS]);
  });

  it('reads nothing while the tab is hidden, and reads at once when it is shown', async () => {
    const times = readTimes();
    openStream();
    render(<ThreadStatsBar job={running} />);
    await tick();

    await setHidden(true);
    await deliver(3);
    await tick(5 * STATS_FALLBACK_POLL_MS);
    expect(times).toEqual([0]);

    await setHidden(false);
    expect(times).toEqual([0, 5 * STATS_FALLBACK_POLL_MS]);
    await tick(5 * STATS_FALLBACK_POLL_MS);
    expect(times).toHaveLength(2);
  });

  it('defers a hidden tab’s read of the final totals until it is shown', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
      .mockResolvedValue(makeStats({ tool_calls: 16 }));
    openStream();
    const { rerender } = render(<ThreadStatsBar job={running} />);
    await tick();
    await setHidden(true);

    closeStream();
    rerender(<ThreadStatsBar job={{ ...running, state: 'done' }} />);
    await tick(5 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    await setHidden(false);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
  });

  it('loads a conversation’s first totals even in a hidden tab', async () => {
    hidden = true;
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    render(<ThreadStatsBar job={running} />);
    await tick();

    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);
    expect(screen.getByText('3 turns · 56 tool calls')).toBeInTheDocument();
  });

  it('updates calls, both timings and both token counts from the turn’s events, without a job state change', async () => {
    openStream();
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(
        makeStats({
          turns: 1,
          tool_calls: 0,
          model_seconds: 0,
          tool_seconds: 0,
          input_tokens: null,
          output_tokens: null,
          tokens_source: 'unavailable',
        }),
      )
      .mockResolvedValueOnce(
        makeStats({
          turns: 1,
          tool_calls: 15,
          model_seconds: 30,
          tool_seconds: 5,
          input_tokens: 384_800,
          output_tokens: 1500,
        }),
      );
    render(<ThreadStatsBar job={running} />);
    await tick();
    expect(screen.getByText('1 turn · 0 tool calls')).toBeInTheDocument();
    expect(screen.getByText('Tokens —')).toBeInTheDocument();

    await deliver();
    await tick(STATS_REFRESH_WINDOW_MS);

    expect(screen.getByText('1 turn · 15 tool calls')).toBeInTheDocument();
    expect(screen.getByText('Model 30s · Tools 5s')).toBeInTheDocument();
    expect(screen.getByText('Input 385k tok · Output 1.5k tok')).toBeInTheDocument();
  });

  it('refreshes while the job is queued', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    render(<ThreadStatsBar job={{ ...running, state: 'queued' }} />);
    await tick(2 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(3);
  });

  it('refreshes a historical turn while another turn in its conversation is active', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    const { rerender } = render(
      <ThreadStatsBar job={{ ...makeJob(), conversationState: 'running' }} />,
    );
    // The running follow-up's stream is not open on this page, and the shown
    // turn's has ended, so only the slow clock can say the totals moved.
    await tick(STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);

    rerender(<ThreadStatsBar job={{ ...makeJob(), conversationState: 'idle' }} />);
    await tick(10 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(3);
  });

  it.each(['done', 'failed', 'cancelled'] as const)(
    'loads final totals immediately on %s, then stops polling',
    async (state) => {
      vi.mocked(getAgentThreadStats)
        .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
        .mockResolvedValueOnce(makeStats({ tool_calls: 16 }));
      const { rerender } = render(<ThreadStatsBar job={running} />);
      await tick();

      rerender(<ThreadStatsBar job={{ ...running, state }} />);
      await tick();
      expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
      await tick(10 * STATS_FALLBACK_POLL_MS);
      expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    },
  );

  it('does not overlap slow requests', async () => {
    let resolve!: (value: AgentThreadStatsApi) => void;
    vi.mocked(getAgentThreadStats).mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    openStream();
    render(<ThreadStatsBar job={running} />);
    await deliver();
    await tick(4 * STATS_REFRESH_WINDOW_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    await act(async () => resolve(makeStats()));
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats({ tool_calls: 57 }));
    await tick(STATS_SETTLE_MS);
    expect(screen.getByText('3 turns · 57 tool calls')).toBeInTheDocument();
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
  });

  it('retains totals on a transient failure and recovers at the next refresh', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(makeStats({ tool_calls: 16 }));
    openStream();
    render(<ThreadStatsBar job={running} />);
    await tick();
    await deliver();
    await tick(STATS_REFRESH_WINDOW_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('3 turns · 15 tool calls')).toBeInTheDocument();

    // Nothing new arrives, but the failed read still owes the totals.
    await tick(STATS_REFRESH_WINDOW_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(3);
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
  });

  it('pauses hidden-tab polling and refreshes immediately on return', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    render(<ThreadStatsBar job={running} />);
    await tick();
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await tick(6_000);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
  });

  it('hides the previous conversation totals when the next conversation cannot load', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats())
      .mockRejectedValueOnce(new Error('offline'));
    const { rerender } = render(<ThreadStatsBar job={running} />);
    await tick();
    expect(screen.getByLabelText('Conversation totals')).toBeInTheDocument();

    rerender(<ThreadStatsBar job={{ ...running, id: 'ajob_2' }} />);
    expect(screen.queryByLabelText('Conversation totals')).not.toBeInTheDocument();
    await tick();
    expect(screen.queryByLabelText('Conversation totals')).not.toBeInTheDocument();
  });

  it('ignores a late running response after the final totals arrive', async () => {
    let resolve!: (value: AgentThreadStatsApi) => void;
    vi.mocked(getAgentThreadStats)
      .mockReturnValueOnce(
        new Promise((done) => {
          resolve = done;
        }),
      )
      .mockResolvedValueOnce(makeStats({ tool_calls: 16 }));
    const { rerender } = render(<ThreadStatsBar job={running} />);
    const signal = vi.mocked(getAgentThreadStats).mock.calls[0][1];

    rerender(<ThreadStatsBar job={makeJob()} />);
    await tick();
    expect(signal?.aborted).toBe(true);
    await act(async () => resolve(makeStats({ tool_calls: 1 })));
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
  });

  it('aborts pending requests and removes polling, stream and visibility listeners on unmount', async () => {
    vi.mocked(getAgentThreadStats).mockReturnValue(new Promise(() => undefined));
    openStream();
    const { unmount } = render(<ThreadStatsBar job={running} />);
    const signal = vi.mocked(getAgentThreadStats).mock.calls[0][1];
    unmount();

    expect(signal?.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await deliver(3);
    closeStream();
    await tick(4 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('formatCount', () => {
  it.each([
    [0, '0'],
    [999, '999'],
    [1000, '1k'],
    [89_700, '89.7k'],
    [5_800_000, '5.8M'],
    [150_000, '150k'],
    [2_400_000_000, '2.4B'],
  ])('formats %i as %s', (value, expected) => {
    expect(formatCount(value)).toBe(expected);
  });

  it('returns null for a missing count', () => {
    expect(formatCount(null)).toBeNull();
    expect(formatCount(undefined)).toBeNull();
  });
});

describe('ThreadStatsBar', () => {
  beforeEach(() => {
    vi.mocked(getAgentThreadStats).mockReset();
  });

  afterEach(() => cleanup());

  it('renders the conversation totals once they load', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());

    render(<ThreadStatsBar job={makeJob()} />);

    expect(await screen.findByText('3 turns · 56 tool calls')).toBeInTheDocument();
    expect(screen.getByLabelText('Conversation totals')).toBeInTheDocument();
  });

  it('stays absent for a thread with no stats rather than showing an empty bar', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(null);

    const { container } = render(<ThreadStatsBar job={makeJob()} />);

    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('does not put an error over the composer when the summary fails', async () => {
    vi.mocked(getAgentThreadStats).mockRejectedValue(new Error('boom'));

    const { container } = render(<ThreadStatsBar job={makeJob()} />);

    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('reloads when the turn ends', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    const running = { id: 'ajob_1', state: 'running' } as AgentJob;

    const { rerender } = render(<ThreadStatsBar job={running} />);
    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalledTimes(1));

    rerender(<ThreadStatsBar job={{ ...running, state: 'done' } as AgentJob} />);

    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalledTimes(2));
  });
});

describe('ThreadStatsBar in Chinese', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.mocked(getAgentThreadStats).mockReset();
  });

  it('states the whole conversation in Chinese, numbers unchanged', () => {
    const zh: Translator = (key, vars) => translate('zh-CN', key, vars);
    const segments = statSegments(makeStats({ failed_tool_calls: 2 }), zh);

    expect(segments.map((segment) => segment.text).join(' | ')).toBe(
      '3 轮 · 56 次工具调用 | 模型 12m 58s · 工具 19.7s | ' +
        '135 tok/s | 缓存命中 0% | 输入 5.8M tok · 输出 89.7k tok',
    );
    expect(segments[0].title).toBe('2 次工具调用返回了错误。');
    expect(
      statSegments(
        makeStats({ input_tokens: null, output_tokens: null, tokens_source: 'unavailable' }),
        zh,
      ).find((segment) => segment.key === 'tokens')?.title,
    ).toBe('此对话的运行时不报告 token 数，因此不显示。');
  });

  it('labels the bar under the composer for a Chinese reader', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats({ turns: 1, tool_calls: 1 }));
    render(
      <LocaleProvider>
        <ThreadStatsBar job={makeJob()} />
      </LocaleProvider>,
    );

    expect(await screen.findByLabelText('对话总计')).toHaveTextContent('1 轮 · 1 次工具调用');
  });
});
