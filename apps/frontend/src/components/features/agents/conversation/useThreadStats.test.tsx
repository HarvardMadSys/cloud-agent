// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentThreadStats, type AgentThreadStatsApi } from '@/lib/api/agents';
import {
  reportJobStreamClosed,
  reportJobStreamEvent,
  reportJobStreamOpened,
} from '@/lib/api/agents/streamActivity';
import { formatDuration, formatTokens } from '@/lib/metricFormat';

import {
  STATS_FALLBACK_POLL_MS,
  STATS_REFRESH_WINDOW_MS,
  STATS_SETTLE_MS,
  nextReadDelay,
  useThreadStats,
} from './useThreadStats';
import type { AgentJob } from '../types';

vi.mock('@/lib/api/agents', () => ({
  getAgentThreadStats: vi.fn(),
}));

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
    cache_write_tokens: 0,
    uncached_input_tokens: 5_800_000,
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

function counted(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

/** The hook's totals as text, so each test reads what a page would be given. */
function Totals({ job }: { job: Pick<AgentJob, 'id' | 'state' | 'conversationState'> }) {
  const { stats } = useThreadStats(job);
  if (!stats) return null;
  const model = formatDuration(stats.model_seconds * 1000);
  const tools = formatDuration(stats.tool_seconds * 1000);
  const input = formatTokens(stats.input_tokens);
  const read = formatTokens(stats.cache_read_tokens);
  return (
    <div aria-label="Conversation totals">
      <p>{`${counted(stats.turns, 'turn')} · ${counted(stats.tool_calls, 'tool call')}`}</p>
      <p>{`Model ${model} · Tools ${tools}`}</p>
      <p>
        {stats.tokens_source === 'unavailable'
          ? 'Tokens —'
          : `Input ${input} (${read} cache read) · Output ${formatTokens(stats.output_tokens)}`}
      </p>
    </div>
  );
}

/** Whether the totals are read, and how many tool calls they hold. */
function Status({ job }: { job: Pick<AgentJob, 'id' | 'state' | 'conversationState'> }) {
  const { stats, status } = useThreadStats(job);
  return <p>{`${status}: ${stats ? counted(stats.tool_calls, 'tool call') : 'no totals'}`}</p>;
}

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

describe('useThreadStats live totals', () => {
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

  it('reads once a window, no more and no less, while events keep arriving', async () => {
    const times = readTimes();
    openStream();
    render(<Totals job={running} />);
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
    render(<Totals job={running} />);
    await tick(2 * STATS_REFRESH_WINDOW_MS);

    await deliver(4);
    await tick(STATS_SETTLE_MS - 1);
    expect(times).toHaveLength(1);
    await tick(1);
    expect(times).toEqual([0, 2 * STATS_REFRESH_WINDOW_MS + STATS_SETTLE_MS]);

    await tick(10 * STATS_REFRESH_WINDOW_MS);
    expect(times).toHaveLength(2);
  });

  it('makes no request while its turn’s stream is open and quiet, reading only for events of the turn it shows', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    openStream();
    openStream('ajob_2');
    render(<Totals job={running} />);
    await tick();

    await deliver(5, 'ajob_2');
    await tick(10 * 60_000);

    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('reads the final totals the moment the turn ends, without waiting for the window', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
      .mockResolvedValue(makeStats({ tool_calls: 16 }));
    openStream();
    const { rerender } = render(<Totals job={running} />);
    await tick();
    await deliver();
    await tick(STATS_SETTLE_MS + 1_000);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    // `job_finished` ends the stream just before the reload reports the end.
    closeStream();
    rerender(<Totals job={{ ...running, state: 'done' }} />);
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
    render(<Totals job={running} />);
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
    render(<Totals job={running} />);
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
    render(<Totals job={running} />);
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
    const { rerender } = render(<Totals job={running} />);
    await tick();
    await setHidden(true);

    closeStream();
    rerender(<Totals job={{ ...running, state: 'done' }} />);
    await tick(5 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(1);

    await setHidden(false);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
  });

  it('loads a conversation’s first totals even in a hidden tab', async () => {
    hidden = true;
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    render(<Totals job={running} />);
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
          cache_read_tokens: null,
          uncached_input_tokens: null,
          cache_hit_ratio: null,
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
          uncached_input_tokens: 384_800,
          output_tokens: 1500,
        }),
      );
    render(<Totals job={running} />);
    await tick();
    expect(screen.getByText('1 turn · 0 tool calls')).toBeInTheDocument();
    expect(screen.getByText('Tokens —')).toBeInTheDocument();

    await deliver();
    await tick(STATS_REFRESH_WINDOW_MS);

    expect(screen.getByText('1 turn · 15 tool calls')).toBeInTheDocument();
    expect(screen.getByText('Model 30s · Tools 5s')).toBeInTheDocument();
    expect(screen.getByText('Input 384.8k (0 cache read) · Output 1.5k')).toBeInTheDocument();
  });

  it('refreshes while the job is queued', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    render(<Totals job={{ ...running, state: 'queued' }} />);
    await tick(2 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(3);
  });

  it('refreshes a historical turn while another turn in its conversation is active', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());
    const { rerender } = render(<Totals job={{ ...makeJob(), conversationState: 'running' }} />);
    // The running follow-up's stream is not open on this page, and the shown
    // turn's has ended, so only the slow clock can say the totals moved.
    await tick(STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);

    rerender(<Totals job={{ ...makeJob(), conversationState: 'idle' }} />);
    await tick(10 * STATS_FALLBACK_POLL_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(3);
  });

  it.each(['failed'] as const)(
    'loads final totals immediately on %s, then stops polling',
    async (state) => {
      vi.mocked(getAgentThreadStats)
        .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
        .mockResolvedValueOnce(makeStats({ tool_calls: 16 }));
      const { rerender } = render(<Totals job={running} />);
      await tick();

      rerender(<Totals job={{ ...running, state }} />);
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
    render(<Totals job={running} />);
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
    render(<Totals job={running} />);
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

  it('says it is loading until the first read answers, and that it failed until a read succeeds', async () => {
    vi.mocked(getAgentThreadStats)
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(makeStats());
    render(<Status job={makeJob()} />);
    expect(screen.getByText('loading: no totals')).toBeInTheDocument();

    await tick();
    expect(screen.getByText('failed: no totals')).toBeInTheDocument();

    // A settled conversation is read again too, a window after the failure.
    await tick(STATS_REFRESH_WINDOW_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('ready: 56 tool calls')).toBeInTheDocument();

    // Read, the settled totals wait for nothing more.
    await tick(10 * STATS_REFRESH_WINDOW_MS);
    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('keeps the totals it read, ready, through a failed read', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats({ tool_calls: 15 }))
      .mockRejectedValueOnce(new Error('offline'));
    openStream();
    render(<Status job={running} />);
    await tick();
    await deliver();
    await tick(STATS_REFRESH_WINDOW_MS);

    expect(getAgentThreadStats).toHaveBeenCalledTimes(2);
    expect(screen.getByText('ready: 15 tool calls')).toBeInTheDocument();
  });

  it('hides the previous conversation totals when the next conversation cannot load', async () => {
    vi.mocked(getAgentThreadStats)
      .mockResolvedValueOnce(makeStats())
      .mockRejectedValueOnce(new Error('offline'));
    const { rerender } = render(<Totals job={running} />);
    await tick();
    expect(screen.getByLabelText('Conversation totals')).toBeInTheDocument();

    rerender(<Totals job={{ ...running, id: 'ajob_2' }} />);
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
    const { rerender } = render(<Totals job={running} />);
    const signal = vi.mocked(getAgentThreadStats).mock.calls[0][1];

    rerender(<Totals job={makeJob()} />);
    await tick();
    expect(signal?.aborted).toBe(true);
    await act(async () => resolve(makeStats({ tool_calls: 1 })));
    expect(screen.getByText('3 turns · 16 tool calls')).toBeInTheDocument();
  });

  it('aborts pending requests and removes polling, stream and visibility listeners on unmount', async () => {
    vi.mocked(getAgentThreadStats).mockReturnValue(new Promise(() => undefined));
    openStream();
    const { unmount } = render(<Totals job={running} />);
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

describe('useThreadStats', () => {
  beforeEach(() => {
    vi.mocked(getAgentThreadStats).mockReset();
  });

  afterEach(() => cleanup());

  it('gives the conversation totals once they load', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(makeStats());

    render(<Totals job={makeJob()} />);

    expect(await screen.findByText('3 turns · 56 tool calls')).toBeInTheDocument();
    expect(screen.getByLabelText('Conversation totals')).toBeInTheDocument();
  });

  it('gives nothing for a thread with no stats, so nothing renders', async () => {
    vi.mocked(getAgentThreadStats).mockResolvedValue(null);

    const { container } = render(<Totals job={makeJob()} />);

    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('gives nothing when the summary fails, so no error is drawn', async () => {
    vi.mocked(getAgentThreadStats).mockRejectedValue(new Error('boom'));

    const { container } = render(<Totals job={makeJob()} />);

    await waitFor(() => expect(getAgentThreadStats).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
