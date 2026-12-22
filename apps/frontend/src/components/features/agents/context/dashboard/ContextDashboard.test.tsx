// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentTrajectoryTimings,
  getRequestComposition,
  getThreadContextDna,
  getThreadContextTiming,
  type AgentJobApi,
  type AgentThreadStatsApi,
  type ContextPointApi,
  type MeasuredPrefixApi,
  type RequestCompositionApi,
  type ThreadContextApi,
  type ThreadTimingApi,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { jobRow } from '@/test/agentJobs';
import { APIError } from '@/lib/utils/errors';
import { ConversationMetricsProvider } from '../../job-detail/conversationMetrics';
import { ContextDashboard } from './ContextDashboard';
import { advancedInUse, type TrendState } from './TrendControls';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getRequestComposition: vi.fn(),
  getThreadContextTiming: vi.fn(),
  getThreadContextDna: vi.fn(),
  getAgentTrajectoryTimings: vi.fn(),
}));

const KEYS = ['user', 'tool_results'];

function point(index: number, overrides: Partial<ContextPointApi> = {}): ContextPointApi {
  return {
    index,
    job_id: 'j',
    turn_no: index < 2 ? 1 : 2,
    attempt_id: index < 2 ? 1 : 2,
    seq: index + 1,
    event_id: 100 + index,
    at: null,
    prompt_tokens: 1000 * (index + 1),
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: 0,
    output_tokens: 10,
    context_window: index === 3 ? 200_000 : null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
    categories: [100 * (index + 1), 200 * (index + 1)],
    step_ms: 1000,
    usage_id: `r${index}`,
    ...overrides,
  };
}

function view(): ThreadContextApi {
  const requests = [0, 1, 2, 3].map((i) => point(i));
  return {
    thread_id: 't',
    generated_at: '2026-10-29T12:00:00Z',
    capabilities: [],
    latest: { point: requests[3], window_share: 0.02, compacted_after: false, turn_active: false },
    peak: requests[3],
    turns: [],
    requests,
    compactions: [],
    largest_changes: [],
    coverage: {
      turns: 2,
      attempts: 2,
      attempts_observed: 2,
      main_requests: 4,
      subagent_requests: 0,
      compactions: 0,
      compactions_unknown_outcome: 0,
      points_omitted: 0,
      unparsed_raw: 0,
    },
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    category_keys: KEYS,
    tokens: {
      basis: 'chars_cjk_v1',
      recorded: [
        { key: 'user', tokens: 400, items: 2 },
        { key: 'tool_results', tokens: 800, items: 3 },
      ],
      recorded_total: 1200,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns_read: 2,
      turns: 2,
      truncated: false,
      provider: {
        requests: 4,
        input_tokens: 10_000,
        cache_read_tokens: 6_000,
        cache_write_tokens: 1_000,
        output_tokens: 40,
        output_unreported: 0,
        subagent_requests: 0,
        subagent_input_tokens: 0,
        subagent_output_tokens: 0,
        cache_hit: 0.6,
      },
      reported_by: 'provider',
    },
  };
}

/** The conversation's reported totals, as `useThreadStats` reads them. */
const STATS: AgentThreadStatsApi = {
  thread_id: 't',
  turns: 2,
  tool_calls: 3,
  failed_tool_calls: 0,
  wall_seconds: 10,
  model_seconds: 6,
  tool_seconds: 4,
  first_output_seconds: null,
  input_tokens: 10_000,
  output_tokens: 40,
  cache_read_tokens: 6_000,
  cache_write_tokens: 1_000,
  uncached_input_tokens: 3_000,
  cache_hit_ratio: 0.6,
  output_tokens_per_second: 20,
  tokens_source: 'runtime',
  timing_source: 'message_events',
};

const TIMING: ThreadTimingApi = {
  active_ms: 10_000,
  totals: {
    reasoning: 0,
    text: 0,
    toolarg: 0,
    tools: 4000,
    unsplit: 6000,
  },
  executions: 2,
  tool_calls: 3,
  tool_calls_unpaired: 1,
  blocks: {},
  segments: [
    { kind: 'unsplit', start_ms: 0, end_ms: 4000 },
    { kind: 'tools', start_ms: 4000, end_ms: 8000 },
    { kind: 'unsplit', start_ms: 8000, end_ms: 10_000 },
  ],
  segments_merged: false,
};

function composition(eventId: number): RequestCompositionApi {
  const request = view().requests.find((p) => p.event_id === eventId)!;
  const n = request.index + 1;
  return {
    thread_id: 't',
    request,
    runtime: 'codex',
    native: null,
    native_relation: null,
    native_status: 'not_offered',
    reconstructed: {
      basis: 'stored_events_transcript_order',
      token_basis: 'chars_cjk_v1',
      categories: [
        { key: 'user_messages', entries: 1, chars: 8, tokens: 6, truncated_entries: 0 },
        { key: 'tool_results', entries: n, chars: 400 * n, tokens: 100 * n, truncated_entries: 0 },
      ],
      entries: [
        {
          category: 'user_messages',
          label: 'prompt',
          event_id: null,
          job_id: 'j',
          turn_no: 1,
          chars: 8,
          tokens: 6,
          preview: 'hello',
          truncated: false,
        },
        ...Array.from({ length: n }, (_, i) => ({
          category: 'tool_results',
          label: `Read ${i}`,
          event_id: 900 + i,
          job_id: 'j',
          turn_no: 1,
          chars: 400,
          tokens: 100,
          preview: `result ${i}`,
          truncated: false,
        })),
      ],
      entries_total: n + 1,
      entries_omitted: 0,
      estimated_tokens: 6 + 100 * n,
      boundary: null,
      excluded: {
        compacted: { entries: 0, chars: 0 },
        superseded_attempts: { entries: 0, chars: 0 },
        subagent: { entries: 0, chars: 0 },
        this_request_output: { entries: 0, chars: 0 },
      },
      copied_turns: 0,
      events_capped: false,
    },
  };
}

/** The request meter's measurement: a 1k system prompt and 2k of tool schemas. */
const PREFIX: MeasuredPrefixApi = {
  source: 'member_request_meter',
  token_basis: 'chars_cjk_v1',
  event_id: 7,
  protocol: 'anthropic_messages',
  mode: 'passthrough',
  system_chars: 4000,
  system_tokens: 1000,
  system_parts: 1,
  tool_count: 3,
  tool_chars: 8000,
  tool_tokens: 2000,
  tools: [],
  tools_omitted: 0,
  other_prefixes: 0,
};

/** Two finished turns of 6s each, as their rows record them: 12s elapsed. */
const JOBS: AgentJobApi[] = [1, 2].map((turn) =>
  jobRow({
    id: `job-${turn}`,
    turn_no: turn,
    state: 'succeeded',
    revision: 1,
    current_attempt_id: turn,
    telemetry_attempt_id: turn,
    duration_ms: 6_000,
    attempt_telemetry: [
      {
        attempt_id: turn,
        attempt_no: 1,
        duration_ms: 6_000,
        continuity_mode: null,
        context_status: null,
      },
    ],
    resources: { tool_time_ms: 2_000, tool_calls: [] } as unknown as AgentJobApi['resources'],
  }),
);

function Harness({
  jobId = 'j',
  conversationKey = 'k',
  data = view(),
  stats = STATS,
  jobs,
}: {
  jobId?: string;
  conversationKey?: string;
  data?: ThreadContextApi;
  stats?: AgentThreadStatsApi | null;
  /** The conversation's turn rows, which the page's metrics read the runs' Elapsed from. */
  jobs?: AgentJobApi[];
}) {
  // The selection is held as ContextView holds it.
  const [selected, setSelected] = useState<number | null>(null);
  const dashboard = (
    <ContextDashboard
      job={{ id: jobId, threadId: conversationKey }}
      conversationKey={conversationKey}
      view={data}
      stats={stats}
      nowMs={Date.parse('2026-10-29T12:00:00Z')}
      selected={selected}
      onSelect={setSelected}
      onOpenPoint={vi.fn()}
      onOpenTurn={vi.fn()}
    />
  );
  if (!jobs) return dashboard;
  return (
    <ConversationMetricsProvider
      job={{ state: 'done', conversationState: 'idle' }}
      jobs={jobs}
      getSteps={() => []}
    >
      {dashboard}
    </ConversationMetricsProvider>
  );
}

function show(props: Parameters<typeof Harness>[0] = {}) {
  return render(
    <LocaleProvider>
      <Harness {...props} />
    </LocaleProvider>,
  );
}

function card(title: string): HTMLElement {
  return screen.getByRole('heading', { name: title }).closest('section')!;
}

/** The card's one-line warning near a full window. */
const NEAR_FULL = /of the window used; compaction may follow/;

/** The card's notes, opened with its (i); a second call reads them again. */
function notesOf(section: HTMLElement): HTMLElement {
  if (!screen.queryByRole('dialog')) {
    fireEvent.click(within(section).getByRole('button', { name: /^About / }));
  }
  return screen.getByRole('dialog');
}

/** Opens the trend's Advanced views, where Delta, DNA, Duration and Adaptive are. */
function openAdvanced(trend: HTMLElement) {
  fireEvent.click(within(trend).getByRole('button', { name: 'Advanced' }));
}

beforeEach(() => {
  vi.mocked(getThreadContextTiming).mockResolvedValue(TIMING);
  // The turn rows carry their own timing; the compact read is not served.
  vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(
    new APIError('UNKNOWN_ERROR', 'Not found', 405),
  );
  vi.mocked(getThreadContextDna).mockImplementation(async (_job, from, to) => ({
    basis: 'chars_cjk_v1',
    requests: Array.from({ length: to - from + 1 }, (_, i) => ({
      index: from + i,
      event_id: 100 + from + i,
      items: [
        ['p1', 'user', 100],
        ...Array.from(
          { length: from + i + 1 },
          (_, k) => [`e${k}`, 'tool_results', 200] as [string, string, number],
        ),
      ],
      folded_items: 0,
      folded_tokens: 0,
    })),
    events_capped: false,
  }));
  vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
    composition(eventId),
  );
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  window.localStorage.clear();
});

describe('ContextDashboard', () => {
  it('reads timing once, and shows its measured parts', async () => {
    show();
    const timing = card('Timing stats');
    expect(await within(timing).findByText('Tool runs')).toBeInTheDocument();
    // One line on the card; the notes have the whole sentence, in its own number.
    expect(notesOf(timing)).toHaveTextContent('1 call had no result and no time.');
    expect(
      within(timing).getByText('2 executions · 3 tool calls · 1 without a time'),
    ).toBeInTheDocument();
    expect(getThreadContextTiming).toHaveBeenCalledTimes(1);
    // What tool runs count, and the Trajectory number it differs from.
    expect(within(timing).getByText('Tool runs').closest('li')!.title).toMatch(
      /The Trajectory’s Using tools times the same calls in the sandbox/,
    );
  });

  it('shows the Trajectory’s Elapsed in the centre, and the start-up and wrap-up as its own slice', async () => {
    show({ jobs: JOBS });
    const timing = card('Timing stats');
    expect(await within(timing).findByText('Start-up and wrap-up')).toBeInTheDocument();

    // Two 6s runs: 12s, of which the recorded spans divide 10s.
    const centre = within(timing).getByText('elapsed').closest('[title]')!;
    expect(centre).toHaveTextContent('12s');
    expect(centre.getAttribute('title')).toMatch(
      /^From each run’s start to its end, summed over the runs. The Trajectory, Context/,
    );
    const overhead = within(timing).getByText('Start-up and wrap-up').closest('li')!;
    expect(overhead).toHaveTextContent('2s');
    expect(overhead).toHaveTextContent('17%');
    expect(overhead.title).toMatch(/^Each run’s time before its first recorded event/);
    // The shares are of the ring, which adds up to the centre.
    expect(within(timing).getByText('Tool runs').closest('li')).toHaveTextContent('33%');
    // The strip's axis names no second total.
    expect(within(timing).queryByText('10s')).not.toBeInTheDocument();
    expect(within(timing).queryByText(/active/i)).not.toBeInTheDocument();
  });

  it('leaves the centre unknown outside a conversation page, with no slice of start-up and wrap-up', async () => {
    show();
    const timing = card('Timing stats');
    expect(await within(timing).findByText('Tool runs')).toBeInTheDocument();
    expect(within(timing).getByText('elapsed').closest('[title]')).toHaveTextContent('—');
    expect(within(timing).queryByText('Start-up and wrap-up')).not.toBeInTheDocument();
    expect(within(timing).getByText('Tool runs').closest('li')).toHaveTextContent('40%');
  });

  it('drops a timing reply for the conversation it no longer shows', async () => {
    let resolveFirst: (value: ThreadTimingApi) => void = () => undefined;
    vi.mocked(getThreadContextTiming)
      .mockImplementationOnce(() => new Promise((resolve) => (resolveFirst = resolve)))
      .mockResolvedValueOnce(null);
    const { rerender } = show({ jobId: 'a', conversationKey: 'a' });
    rerender(
      <LocaleProvider>
        <Harness jobId="b" conversationKey="b" />
      </LocaleProvider>,
    );
    await act(async () => resolveFirst(TIMING));
    expect(screen.queryByText('Tool runs')).not.toBeInTheDocument();
  });

  it('switches the token basis between reported usage and estimated content', async () => {
    show();
    const tokens = card('Token stats');
    // Reported first: the conversation's totals, as each turn's usage line reads them.
    expect(within(tokens).getByRole('button', { name: 'Reported' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(tokens).getByText('6k')).toBeInTheDocument();
    expect(within(tokens).getByText('Cache hit 60%')).toBeInTheDocument();

    fireEvent.click(within(tokens).getByRole('button', { name: 'Estimated' }));
    expect(within(tokens).getByRole('button', { name: 'Estimated' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    // The estimates replace the reported counts in the ring.
    expect(within(tokens).getAllByText('1.2k').length).toBeGreaterThan(0);
    expect(within(tokens).queryByText('6k')).not.toBeInTheDocument();
  });

  it('offers duration once a request joins a measured latency', async () => {
    show();
    const trend = card('Context trend');
    openAdvanced(trend);
    const duration = within(trend).getByRole('button', { name: 'Duration' });
    await vi.waitFor(() => expect(duration).toBeEnabled());
    fireEvent.click(duration);
    expect(duration).toHaveAttribute('aria-pressed', 'true');
  });

  it('marks items new since the compared request, by identity', async () => {
    show();
    const browser = card('Context browser');
    const row = await within(browser).findByRole('button', { name: /Tool results/ });
    await vi.waitFor(() => expect(row).toHaveTextContent('+1'));
    fireEvent.click(row);
    expect(within(browser).getByText('1 new since the compared request')).toBeInTheDocument();
    expect(within(browser).getAllByText('new')).toHaveLength(1);
    fireEvent.change(within(browser).getByRole('searchbox'), { target: { value: 'nothing' } });
    expect(within(browser).getByText('No item in this category matches.')).toBeInTheDocument();
  });

  it('drops a composition reply for a request no longer selected', async () => {
    const pending = new Map<number, (value: RequestCompositionApi) => void>();
    vi.mocked(getRequestComposition).mockImplementation(
      (_job, eventId) => new Promise((resolve) => pending.set(eventId, resolve)),
    );
    show();
    const browser = card('Context browser');
    fireEvent.keyDown(screen.getByRole('group', { name: /Context chart\. Columns: 4\./ }), {
      key: 'ArrowLeft',
    });
    await vi.waitFor(() => expect(pending.has(102)).toBe(true));
    await act(async () => pending.get(103)?.(composition(103)));
    // Request 4's reply arrives after request 3 was chosen: not shown.
    expect(within(browser).queryByText('406')).not.toBeInTheDocument();
    await act(async () => pending.get(102)?.(composition(102)));
    expect(within(browser).queryByText('306')).toBeInTheDocument();
  });

  it('draws the window card and the browser from one read and one ledger of the request', async () => {
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) => ({
      ...composition(eventId),
      prefix: PREFIX,
      platform: [{ key: 'skill', tokens: 50 }],
    }));
    show();
    const latest = card('What the agent sees now');
    const browser = card('Context browser');
    // Request 4: the measured prefix (3k), the platform's skills (50) and the
    // stored items (406), one total in both cards.
    const sentence = '3.5k';
    expect(await within(latest).findByText(sentence)).toBeInTheDocument();
    expect(within(browser).getByText(sentence)).toBeInTheDocument();
    expect(vi.mocked(getRequestComposition).mock.calls.filter(([, id]) => id === 103)).toHaveLength(
      1,
    );
    // The window card's bar lists the parts the browser lists.
    for (const label of ['System prompt', 'Tool schemas', 'Skills', 'Tool results']) {
      expect(within(latest).getByText(label)).toBeInTheDocument();
      expect(within(browser).getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(within(latest).queryByText('not recorded')).not.toBeInTheDocument();
    // What the platform added has a size and no items to search.
    fireEvent.click(within(browser).getByRole('button', { name: /Skills/ }));
    expect(within(browser).getByText(/of this is text the platform added/)).toBeInTheDocument();
    expect(within(browser).queryByRole('searchbox')).not.toBeInTheDocument();
  });

  it('reads the newest turn’s request again with each read of the view', async () => {
    // The request meter's measurement reaches the attempt after its requests are listed.
    let measured = false;
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) => ({
      ...composition(eventId),
      prefix: measured ? PREFIX : null,
    }));
    const { rerender } = show();
    expect(await within(card('What the agent sees now')).findByText('406')).toBeInTheDocument();
    expect(within(card('What the agent sees now')).getAllByText('not recorded')).toHaveLength(2);

    measured = true;
    rerender(
      <LocaleProvider>
        <Harness data={{ ...view(), generated_at: '2026-10-29T12:00:05Z' }} />
      </LocaleProvider>,
    );
    const latest = card('What the agent sees now');
    expect(await within(latest).findByText('3.4k')).toBeInTheDocument();
    expect(within(latest).queryByText('not recorded')).not.toBeInTheDocument();
  });

  it('keeps an earlier turn’s request through a new read of the view, but never a missing one', async () => {
    let stored = false;
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
      eventId === 101 && !stored ? null : composition(eventId),
    );
    const reads = (eventId: number) =>
      vi.mocked(getRequestComposition).mock.calls.filter(([, id]) => id === eventId).length;
    const { rerender } = show();
    const chart = () => screen.getByRole('group', { name: /Context chart\. Columns: 4\./ });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    // Request 2, of run 1, before its events could be read.
    expect(
      await within(card('Selected request')).findByText(
        'No recorded composition for this request.',
      ),
    ).toBeInTheDocument();

    // Not kept: shown again, it is read again.
    stored = true;
    fireEvent.keyDown(chart(), { key: 'ArrowRight' });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    expect(await within(card('Selected request')).findByText('206')).toBeInTheDocument();

    // Run 1 is over: a new read of the view does not read its requests again.
    const before = [reads(100), reads(101)];
    await act(async () => {
      rerender(
        <LocaleProvider>
          <Harness data={{ ...view(), generated_at: '2026-10-29T12:00:05Z' }} />
        </LocaleProvider>,
      );
    });
    expect([reads(100), reads(101)]).toEqual(before);
    expect(within(card('Selected request')).getByText('206')).toBeVisible();
  });

  it('names the system prompt and tool schemas in the window card when nothing measured them', async () => {
    show();
    const latest = card('What the agent sees now');
    expect(await within(latest).findByText('406')).toBeInTheDocument();
    expect(within(latest).getByText('System prompt')).toBeInTheDocument();
    expect(within(latest).getByText('Tool schemas')).toBeInTheDocument();
    expect(within(latest).getAllByText('not recorded')).toHaveLength(2);
  });

  it('gives a read with nothing recorded the browser’s sentence, not a missing read’s', async () => {
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) => {
      const read = composition(eventId);
      return {
        ...read,
        reconstructed: {
          ...read.reconstructed,
          categories: read.reconstructed.categories.map((category) => ({
            ...category,
            entries: 0,
            chars: 0,
            tokens: 0,
          })),
          entries: [],
          entries_total: 0,
          estimated_tokens: 0,
        },
      };
    });
    show();
    const latest = card('What the agent sees now');
    const sentence = '0';
    expect(await within(latest).findByText(sentence)).toBeInTheDocument();
    expect(within(card('Context browser')).getByText(/^Parts, estimated/)).toHaveTextContent(
      /^Parts, estimated 0$/,
    );
    expect(
      within(latest).queryByText('No recorded composition for this request.'),
    ).not.toBeInTheDocument();
    expect(within(latest).getAllByText('not recorded')).toHaveLength(2);
  });

  it('shows the window share only for a reported window', async () => {
    show();
    const latest = card('What the agent sees now');
    expect(within(latest).getByText('2.0%')).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('group', { name: /Context chart\. Columns: 4\./ }), {
      key: 'ArrowLeft',
    });
    const selected = card('Selected request');
    expect(within(selected).queryByText(/^\d+\.\d%$/)).toBeNull();
    expect(within(selected).getByText('Window not reported')).toBeInTheDocument();
    expect(notesOf(selected)).toHaveTextContent('so no share is shown.');
  });

  it('keeps the selected request in a strip of the trend card, following the selection', async () => {
    show();
    const trend = card('Context trend');
    const strip = within(trend).getByRole('group', { name: 'Request details' });
    expect(within(strip).getByText('Request 4 · run 2 · 4k')).toBeInTheDocument();
    expect(within(strip).getByText(/0 written · 0 uncached/)).toHaveAttribute(
      'title',
      expect.stringMatching(/billing, not more content/),
    );
    // The browser's own navigation moves the trend's strip too.
    const browser = card('Context browser');
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 3 · run 2 · 3k')).toBeInTheDocument();
    expect(await within(browser).findByText('Request 3 · run 2')).toBeInTheDocument();
    // No second full-width detail panel.
    expect(screen.getAllByRole('group', { name: 'Request details' })).toHaveLength(1);
  });

  it('measures its own width: two columns, the top pair, or one column', () => {
    const widths = [900, 700, 390];
    const observers: Array<() => void> = [];
    class FakeObserver {
      constructor(private readonly callback: ResizeObserverCallback) {}
      observe() {
        observers.push(() =>
          this.callback(
            [{ contentRect: { width: widths[0] } } as ResizeObserverEntry],
            this as unknown as ResizeObserver,
          ),
        );
      }
      disconnect() {}
      unobserve() {}
    }
    vi.stubGlobal('ResizeObserver', FakeObserver);
    try {
      for (const [width, layout] of [
        [900, 'wide'],
        [700, 'medium'],
        [390, 'narrow'],
      ] as const) {
        widths[0] = width;
        observers.length = 0;
        const { container, unmount } = show();
        act(() => observers.forEach((fire) => fire()));
        const root = container.querySelector('[data-layout]')!;
        expect(root).toHaveAttribute('data-layout', layout);
        const browser = card('Context browser');
        const trend = card('Context trend');
        // Wide: the browser beside the window and trend; otherwise below them.
        if (layout === 'wide') {
          expect(browser.parentElement?.className).toMatch(/grid-cols-/);
        } else {
          expect(browser.parentElement?.className).not.toMatch(/grid-cols-/);
        }
        expect(browser.parentElement).toContainElement(trend);
        expect(trend.compareDocumentPosition(browser)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        unmount();
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('keeps the exact request while the chart highlights its turn column', async () => {
    const data = view();
    // 130 turns of two requests each, so the default window (last 120) hides
    // the early turns.
    data.requests = Array.from({ length: 260 }, (_, i) =>
      point(i, {
        turn_no: 1 + Math.floor(i / 2),
        job_id: `t${1 + Math.floor(i / 2)}`,
        attempt_id: 1 + Math.floor(i / 2),
        event_id: 100 + i,
        usage_id: null,
      }),
    );
    data.latest = { ...data.latest!, point: data.requests[259] };
    function Jump() {
      const [selected, setSelected] = useState<number | null>(null);
      return (
        <>
          <button type="button" onClick={() => setSelected(4)}>
            jump
          </button>
          <ContextDashboard
            job={{ id: 'j' }}
            conversationKey="k"
            view={data}
            nowMs={0}
            selected={selected}
            onSelect={setSelected}
            onOpenPoint={vi.fn()}
            onOpenTurn={vi.fn()}
          />
        </>
      );
    }
    render(
      <LocaleProvider>
        <Jump />
      </LocaleProvider>,
    );
    const trend = card('Context trend');
    fireEvent.click(within(trend).getByRole('button', { name: 'Run' }));
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    // Request 5 is turn 3's first request, not the turn's last (request 6).
    fireEvent.click(screen.getByRole('button', { name: 'jump' }));
    expect(within(trend).getByText('Showing 3–122 of 130')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 3 · Requests 2/)).toBeInTheDocument();
    const strip = within(trend).getByRole('group', { name: 'Request details' });
    expect(within(strip).getByText('Request 5 · run 3 · 5k')).toBeInTheDocument();
    // Arrow keys move turn columns, and select that turn's own last request.
    fireEvent.keyDown(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 130\./ }),
      {
        key: 'ArrowRight',
      },
    );
    expect(within(trend).getByText(/Run 4 · Requests 2/)).toBeInTheDocument();
    expect(within(strip).getByText('Request 8 · run 4 · 8k')).toBeInTheDocument();
    // The browser shows the same exact request.
    expect(
      await within(card('Context browser')).findByText('Request 8 · run 4'),
    ).toBeInTheDocument();
  });

  it('aggregates by turn with DNA only per step, and navigates by request as the turnaround follows its turn', async () => {
    show();
    const trend = card('Context trend');
    expect(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 4\./ }),
    ).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Run' }));
    expect(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 2\./ }),
    ).toBeInTheDocument();
    openAdvanced(trend);
    expect(within(trend).getByRole('button', { name: 'DNA' })).toBeDisabled();
    const strip = within(trend).getByRole('group', { name: 'Request details' });
    const browser = card('Context browser');
    // Turn 2's column stands for request 4 (its last); going back one request
    // keeps the chart on turn 2 but shows request 3 exactly.
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 3 · run 2 · 3k')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 2 · Requests 2/)).toBeInTheDocument();
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 2 · run 1 · 2k')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 1 · Requests 2/)).toBeInTheDocument();
    // Nothing to move along on an empty chart: no selection is made.
    cleanup();
    show({ data: { ...view(), requests: [], latest: null, peak: null } });
    const empty = card('Context trend');
    expect(
      within(empty).getByRole('group', { name: /Context chart\. Columns: 0\./ }),
    ).toBeInTheDocument();
    expect(within(empty).getByRole('button', { name: 'Overview' })).toBeDisabled();
    fireEvent.keyDown(within(empty).getByRole('group', { name: /Context chart\. Columns: 0\./ }), {
      key: 'ArrowLeft',
    });
    expect(screen.queryByRole('group', { name: 'Request details' })).not.toBeInTheDocument();
  });

  it('replaces the browsing window with the whole conversation, and puts the window back', () => {
    const data = view();
    data.requests = Array.from({ length: 130 }, (_, i) =>
      point(i, {
        turn_no: 1 + Math.floor(i / 10),
        event_id: 100 + i,
        usage_id: null,
      }),
    );
    data.latest = { ...data.latest!, point: data.requests[129] };
    show({ data });
    const trend = card('Context trend');
    // The old miniature navigator and its buttons are gone before Overview is used.
    expect(within(trend).queryByRole('button', { name: 'Earlier' })).not.toBeInTheDocument();
    expect(within(trend).queryByRole('button', { name: 'Later' })).not.toBeInTheDocument();
    expect(within(trend).queryByRole('button', { name: 'All' })).not.toBeInTheDocument();
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    const overview = within(trend).getByRole('button', { name: 'Overview' });
    expect(overview).toHaveAttribute('aria-pressed', 'false');
    expect(overview.className).not.toMatch(/text-accent/);
    // Adaptive's own style never leaks onto Overview.
    openAdvanced(trend);
    const adaptive = within(trend).getByRole('button', { name: 'Adaptive' });
    fireEvent.click(adaptive);
    expect(adaptive.className).toMatch(/text-accent/);
    expect(overview.className).not.toMatch(/text-accent/);
    fireEvent.click(adaptive);
    fireEvent.click(overview);
    expect(overview).toHaveAttribute('aria-pressed', 'true');
    expect(overview.className).toMatch(/text-accent/);
    expect(adaptive.className).not.toMatch(/text-accent/);
    expect(within(trend).getByText('Showing 1–130 of 130')).toBeInTheDocument();
    // The whole conversation is drawn, but the request count is unchanged: no read.
    expect(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 130\./ }),
    ).toBeInTheDocument();
    expect(within(trend).getByRole('button', { name: 'DNA' })).toBeDisabled();
    expect(within(trend).getByRole('button', { name: 'Adaptive' })).toBeDisabled();
    // Off restores the range that was being browsed, not the latest one.
    fireEvent.click(overview);
    expect(overview).toHaveAttribute('aria-pressed', 'false');
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
  });

  it('leaves DNA for Overview without reading more items, and keeps the range', async () => {
    show();
    const trend = card('Context trend');
    expect(getThreadContextDna).not.toHaveBeenCalled();
    openAdvanced(trend);
    fireEvent.click(within(trend).getByRole('button', { name: 'DNA' }));
    await vi.waitFor(() =>
      expect(getThreadContextDna).toHaveBeenCalledWith('j', 0, 3, expect.anything()),
    );
    expect(getThreadContextDna).toHaveBeenCalledTimes(1);
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByRole('button', { name: 'DNA' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(within(trend).getByRole('button', { name: 'DNA' })).toBeDisabled();
    // Toggling the view read no more items.
    await act(async () => undefined);
    expect(getThreadContextDna).toHaveBeenCalledTimes(1);
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByText('Showing 1–4 of 4')).toBeInTheDocument();
  });

  it('keeps the saved range through repeated refreshes and mode changes after an append', () => {
    const points = (count: number) =>
      Array.from({ length: count }, (_, i) =>
        point(i, { turn_no: 1 + Math.floor(i / 10), event_id: 100 + i, usage_id: null }),
      );
    const first = view();
    first.requests = points(130);
    first.latest = { ...first.latest!, point: first.requests[129] };
    // A refresh rebuilds equal data as fresh objects; latency and mode also
    // change the column objects without changing which request is selected.
    const refreshed = view();
    refreshed.requests = points(135);
    refreshed.latest = { ...refreshed.latest!, point: refreshed.requests[134] };
    const refreshedAgain = view();
    refreshedAgain.requests = points(135);
    refreshedAgain.latest = { ...refreshedAgain.latest!, point: refreshedAgain.requests[134] };
    const { rerender } = render(
      <LocaleProvider>
        <Harness data={first} />
      </LocaleProvider>,
    );
    const trend = card('Context trend');
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    rerender(
      <LocaleProvider>
        <Harness data={refreshed} />
      </LocaleProvider>,
    );
    expect(within(trend).getByText('Showing 1–135 of 135')).toBeInTheDocument();
    rerender(
      <LocaleProvider>
        <Harness data={refreshedAgain} />
      </LocaleProvider>,
    );
    openAdvanced(trend);
    fireEvent.click(within(trend).getByRole('button', { name: 'Delta' }));
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByText('Showing 11–130 of 135')).toBeInTheDocument();
  });

  it('translates, but does not move, the saved range on a granularity change after append', () => {
    const points = (count: number) =>
      Array.from({ length: count }, (_, i) =>
        point(i, { turn_no: 1 + Math.floor(i / 10), event_id: 100 + i, usage_id: null }),
      );
    const first = view();
    first.requests = points(130);
    first.latest = { ...first.latest!, point: first.requests[129] };
    const grown = view();
    grown.requests = points(135);
    grown.latest = { ...grown.latest!, point: grown.requests[134] };
    const { rerender } = render(
      <LocaleProvider>
        <Harness data={first} />
      </LocaleProvider>,
    );
    const trend = card('Context trend');
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    rerender(
      <LocaleProvider>
        <Harness data={grown} />
      </LocaleProvider>,
    );
    // No request was picked: the append only advanced the default latest one.
    fireEvent.click(within(trend).getByRole('button', { name: 'Run' }));
    expect(within(trend).getByText('Showing 1–14 of 14')).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    // The turns the original step range covered, not the appended turn 14.
    expect(within(trend).getByText('Showing 2–13 of 14')).toBeInTheDocument();
  });

  it('leaves Overview when the conversation changes', () => {
    const { rerender } = show();
    const trend = card('Context trend');
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByRole('button', { name: 'Overview' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    rerender(
      <LocaleProvider>
        <Harness conversationKey="other" />
      </LocaleProvider>,
    );
    expect(within(card('Context trend')).getByRole('button', { name: 'Overview' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });

  it('restores the range around a request selected outside the trend while Overview is on', async () => {
    const data = view();
    data.requests = Array.from({ length: 130 }, (_, i) =>
      point(i, { turn_no: 1 + Math.floor(i / 10), event_id: 100 + i, usage_id: null }),
    );
    data.latest = { ...data.latest!, point: data.requests[129] };
    function Jump() {
      const [selected, setSelected] = useState<number | null>(null);
      return (
        <>
          <button type="button" onClick={() => setSelected(2)}>
            jump
          </button>
          <ContextDashboard
            job={{ id: 'j' }}
            conversationKey="k"
            view={data}
            nowMs={0}
            selected={selected}
            onSelect={setSelected}
            onOpenPoint={vi.fn()}
            onOpenTurn={vi.fn()}
          />
        </>
      );
    }
    render(
      <LocaleProvider>
        <Jump />
      </LocaleProvider>,
    );
    const trend = card('Context trend');
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    fireEvent.click(screen.getByRole('button', { name: 'jump' }));
    // The whole conversation still shows; the saved range now contains request 3.
    expect(within(trend).getByText('Showing 1–130 of 130')).toBeInTheDocument();
    expect(within(trend).getByText('Request 3 · run 1 · 3k')).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByText('Showing 3–122 of 130')).toBeInTheDocument();
    expect(
      await within(card('Context browser')).findByText('Request 3 · run 1'),
    ).toBeInTheDocument();
  });

  it('keeps the closer-look views behind Advanced, and counts those in use while it is closed', () => {
    show();
    const trend = card('Context trend');
    const advanced = within(trend).getByRole('button', { name: 'Advanced' });
    expect(advanced).toHaveAttribute('aria-expanded', 'false');
    for (const name of ['Delta', 'Areas', 'DNA', 'Duration', 'Adaptive']) {
      expect(within(trend).queryByRole('button', { name })).not.toBeInTheDocument();
    }
    // The everyday controls stay in view.
    expect(within(trend).getByRole('button', { name: 'Run' })).toBeInTheDocument();
    expect(within(trend).getByRole('button', { name: 'Overview' })).toBeInTheDocument();
    fireEvent.click(advanced);
    expect(advanced).toHaveAttribute('aria-expanded', 'true');
    // The button names what it opens; the opened views are not a second "Advanced".
    const views = document.getElementById(advanced.getAttribute('aria-controls')!)!;
    expect(within(views).getByRole('button', { name: 'Delta' })).toBeInTheDocument();
    expect(within(trend).queryByRole('group', { name: 'Advanced' })).not.toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Delta' }));
    fireEvent.click(advanced);
    // Closed again, it says a view is on, and the chart still shows changes.
    expect(within(trend).getByRole('button', { name: 'Advanced (1 on)' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(within(trend).queryByRole('button', { name: 'Delta' })).not.toBeInTheDocument();
    expect(within(trend).getByText(/run 2 · observed \+1k/)).toBeInTheDocument();
  });

  it('counts a closed Advanced view only while it applies to the plot', () => {
    show();
    const trend = card('Context trend');
    openAdvanced(trend);
    fireEvent.click(within(trend).getByRole('button', { name: 'DNA' }));
    fireEvent.click(within(trend).getByRole('button', { name: 'Advanced' }));
    expect(within(trend).getByRole('button', { name: 'Advanced (1 on)' })).toBeInTheDocument();
    // Per run DNA is disabled and draws nothing, so the closed button counts none.
    fireEvent.click(within(trend).getByRole('button', { name: 'Run' }));
    expect(within(trend).getByRole('button', { name: 'Advanced' })).toBeInTheDocument();
    // The same for a kept Adaptive scale under Overview and Duration with no step times.
    const state: TrendState = {
      granularity: 'step',
      mode: 'total',
      view: 'areas',
      adaptive: true,
      overlay: 'duration',
    };
    const applies = { overview: false, dnaAllowed: true, hasDuration: true };
    expect(advancedInUse(state, applies)).toBe(2);
    expect(advancedInUse(state, { ...applies, overview: true })).toBe(1);
    expect(advancedInUse(state, { ...applies, hasDuration: false })).toBe(1);
    expect(advancedInUse({ ...state, mode: 'delta' }, { ...applies, overview: true })).toBe(2);
  });

  it('explains its terms on hover, and marks each one that does', async () => {
    show();
    const trend = card('Context trend');
    openAdvanced(trend);
    const tips: [string, RegExp][] = [
      ['Areas', /^Areas: the stored text each request carried, stacked by category/],
      ['DNA', /^DNA: each request drawn as the stored items it carried/],
      ['Adaptive', /^Adaptive scale: fit the height to the requests shown/],
      ['Delta', /^Delta: how much each request’s stored text grew or shrank/],
    ];
    for (const [name, tip] of tips) {
      const button = within(trend).getByRole('button', { name });
      expect(button.getAttribute('title')).toMatch(tip);
      expect(within(button).getByText(name)).toHaveClass('decoration-dotted');
    }
    // A plain option has no hover text and no mark.
    expect(within(trend).getByRole('button', { name: 'Total' })).not.toHaveAttribute('title');
    const timing = card('Timing stats');
    const harness = await within(timing).findByText('Model + harness');
    expect(harness.closest('li')!.title).toMatch(/^Model \+ harness: time outside tool runs/);
    expect(harness).toHaveClass('decoration-dotted');
    const latest = card('What the agent sees now');
    const rest = await within(latest).findByText('Rest of the input, not itemized');
    expect(rest).toHaveClass('decoration-dotted');
    expect(rest.closest('li')!.title).toMatch(
      /^The part of the reported input that no record itemizes: here the system prompt and tool schemas/,
    );
  });

  it('says what the next request sends under the latest request, and warns from 70% of the window', async () => {
    const data = view();
    const nearlyFull = point(3, { prompt_tokens: 150_000 });
    data.requests = [...data.requests.slice(0, 3), nearlyFull];
    data.latest = { ...data.latest!, point: nearlyFull };
    show({ data });
    const latest = card('What the agent sees now');
    // One short line on the card. Nothing says the conversation continues, so
    // both notes behind the (i) say what follows if it does.
    expect(within(latest).getByText(NEAR_FULL)).toHaveTextContent(/^75%/);
    expect(notesOf(latest)).toHaveTextContent(
      /Next request\. If the conversation continues, it sends these parts again, with this request’s reply/,
    );
    expect(notesOf(latest)).toHaveTextContent(
      /75% of the reported window is in use\. If the conversation continues, the agent may compact it/,
    );
    // Another request is not the next one's starting point; the card leads back.
    fireEvent.keyDown(screen.getByRole('group', { name: /Context chart\. Columns: 4\./ }), {
      key: 'ArrowLeft',
    });
    const selected = card('Selected request');
    expect(notesOf(selected)).not.toHaveTextContent('Next request.');
    expect(within(selected).queryByText(NEAR_FULL)).not.toBeInTheDocument();
    fireEvent.click(within(selected).getByRole('button', { name: 'Show the latest request' }));
    expect(card('What the agent sees now')).toBeInTheDocument();
    expect(within(card('Context browser')).getByText('Request 4 · run 2')).toBeInTheDocument();
  });

  it('warns from exactly 70% of the window, and not just under it', () => {
    const at = (prompt_tokens: number) => {
      const data = view();
      const latest = point(3, { prompt_tokens });
      data.requests = [...data.requests.slice(0, 3), latest];
      data.latest = { ...data.latest!, point: latest };
      return data;
    };
    // 140k of 200k is the threshold itself.
    show({ data: at(140_000) });
    expect(screen.getByText(NEAR_FULL)).toHaveTextContent(/^70%/);
    cleanup();
    // One token under it rounds to 70% but is below the share: no warning.
    show({ data: at(139_999) });
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    expect(notesOf(card('What the agent sees now'))).toHaveTextContent('Next request.');
  });

  it('warns of a compaction only from 70% of a reported window, and not after one', () => {
    // 2% of the window: the next request is described, with no warning.
    show();
    expect(notesOf(card('What the agent sees now'))).toHaveTextContent('Next request.');
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    cleanup();
    // No reported window: no share to warn about.
    const unknown = view();
    const noWindow = point(3, { prompt_tokens: 150_000, context_window: null });
    unknown.requests = [...unknown.requests.slice(0, 3), noWindow];
    unknown.latest = { ...unknown.latest!, point: noWindow };
    show({ data: unknown });
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    cleanup();
    // A compaction came after it: the card says so, and nothing about sending these parts again.
    const compacted = view();
    const full = point(3, { prompt_tokens: 190_000 });
    compacted.requests = [...compacted.requests.slice(0, 3), full];
    compacted.latest = { ...compacted.latest!, point: full, compacted_after: true };
    show({ data: compacted });
    const latest = card('Last request before the compaction');
    expect(notesOf(latest)).toHaveTextContent(/compacted the context after this request/);
    expect(notesOf(latest)).not.toHaveTextContent('Next request.');
    expect(within(latest).queryByText(NEAR_FULL)).not.toBeInTheDocument();
  });

  it('opens the system prompt row to say what is known of its text', async () => {
    show();
    let browser = card('Context browser');
    let row = await within(browser).findByRole('button', { name: /System prompt/ });
    expect(row).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(row);
    expect(row).toHaveAttribute('aria-expanded', 'true');
    expect(within(browser).getByText(/nothing measured it for these runs/)).toBeInTheDocument();
    expect(
      within(browser).getByText(
        'The platform records only the system prompt’s size, never its text, so the text cannot be shown here.',
      ),
    ).toBeInTheDocument();
    cleanup();
    const prefix: MeasuredPrefixApi = {
      source: 'member_request_meter',
      token_basis: 'chars_cjk_v1',
      event_id: 7,
      protocol: 'anthropic_messages',
      mode: 'passthrough',
      system_chars: 6800,
      system_tokens: 1700,
      system_parts: 1,
      tool_count: 3,
      tool_chars: 8000,
      tool_tokens: 2000,
      tools: [],
      tools_omitted: 0,
      other_prefixes: 0,
    };
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) => ({
      ...composition(eventId),
      prefix,
    }));
    show();
    browser = card('Context browser');
    row = await within(browser).findByRole('button', { name: /System prompt/ });
    expect(row).toHaveTextContent('1.7k');
    fireEvent.click(row);
    expect(
      within(browser).getByText('6,800 characters in one part, measured as the request was sent.'),
    ).toBeInTheDocument();
    expect(within(browser).getByText(/never its text/)).toBeInTheDocument();
  });

  it('answers in Chinese', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    show();
    expect(await screen.findByRole('heading', { name: '上下文趋势' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '上下文浏览器' })).toBeInTheDocument();
  });
});
