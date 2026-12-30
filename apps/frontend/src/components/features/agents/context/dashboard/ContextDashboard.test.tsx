// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getRequestComposition,
  getThreadContextDna,
  getThreadContextTiming,
  type AgentJobApi,
  type AgentThreadStatsApi,
  type ContextPointApi,
  type DnaBandsApi,
  type MeasuredPrefixApi,
  type RequestCompositionApi,
  type ThreadContextApi,
  type ThreadTimingApi,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { NO_TRAJECTORY } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { threadStats } from '@/test/responses';
import {
  compositionCategory,
  compositionEntry,
  contextPoint,
  promptEntry,
  requestComposition,
  threadContext,
  threadTiming,
} from '@/test/threadContext';
import { ConversationMetricsProvider } from '../../job-detail/conversationMetrics';
import { ContextDashboard } from './ContextDashboard';
import { advancedInUse, type TrendState } from './TrendControls';

const TREND_REF = { current: null };

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getRequestComposition: vi.fn(),
  getThreadContextTiming: vi.fn(),
  getThreadContextDna: vi.fn(),
}));

/** One of four requests, two in each run, or of a longer conversation whose test names its run. */
function point(index: number, overrides: Partial<ContextPointApi> = {}): ContextPointApi {
  return contextPoint(index, {
    turn_no: index < 2 ? 1 : 2,
    prompt_tokens: 1000 * (index + 1),
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: 0,
    output_tokens: 10,
    context_window: index === 3 ? 200_000 : null,
    categories: [100 * (index + 1), 200 * (index + 1)],
    step_ms: 1000,
    ...overrides,
  });
}

function view(requests = [0, 1, 2, 3].map((index) => point(index))): ThreadContextApi {
  return threadContext({
    requests,
    category_keys: ['user', 'tool_results'],
    recorded: {
      shares: [
        { key: 'user', tokens: 400, items: 2 },
        { key: 'tool_results', tokens: 800, items: 3 },
      ],
      total_tokens: 1200,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns: 2,
      truncated: false,
    },
  });
}

/** The conversation with `latest` as its fourth request. */
const endingWith = (latest: Partial<ContextPointApi>) =>
  view([point(0), point(1), point(2), point(3, latest)]);

/** `count` requests, ten in each run. */
const longView = (count: number) =>
  view(Array.from({ length: count }, (_, i) => point(i, { turn_no: 1 + Math.floor(i / 10) })));

/** The conversation's reported totals, as `useThreadStats` reads them. */
const STATS = threadStats({
  turns: 2,
  prompt_tokens: 10_000,
  input_tokens: 10_000,
  output_tokens: 40,
  cache_read_tokens: 6_000,
  cache_write_tokens: 1_000,
  uncached_input_tokens: 3_000,
  cache_hit_ratio: 0.6,
  output_tokens_per_second: 20,
});

const TIMING = threadTiming({
  active_ms: 10_000,
  totals: { reasoning: 0, text: 0, toolarg: 0, tools: 4000, unsplit: 6000 },
  executions: 2,
  tool_calls: 3,
  untimed_tool_calls: 1,
  segments: [
    { kind: 'unsplit', start_ms: 0, end_ms: 4000 },
    { kind: 'tools', start_ms: 4000, end_ms: 8000 },
    { kind: 'unsplit', start_ms: 8000, end_ms: 10_000 },
  ],
});

/** The prompt, and what a tool printed for each request so far. */
function composition(
  spanId: string,
  fields: Parameters<typeof requestComposition>[2] = {},
): RequestCompositionApi {
  const request = view().requests.find((one) => one.span_id === spanId)!;
  const results = Array.from({ length: request.index + 1 }, (_, i) =>
    compositionEntry({
      name: `Read ${i}`,
      span_id: `1:${20 + i}`,
      position: i + 1,
      tokens: 100,
      preview: `result ${i}`,
    }),
  );
  return requestComposition(
    request,
    [promptEntry({ tokens: 6, preview: 'hello' }), ...results],
    fields,
  );
}

/** The request meter's measurement: a 1K system prompt and 2K of tool schemas. */
const PREFIX: MeasuredPrefixApi = {
  system_chars: 4000,
  system_tokens: 1000,
  system_parts: 1,
  tool_count: 3,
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
  }),
);

function Harness({
  jobId = 'j',
  data = view(),
  stats = STATS,
  jobs,
}: {
  jobId?: string;
  data?: ThreadContextApi;
  stats?: AgentThreadStatsApi | null;
  /** The conversation's turn rows, which the page's metrics read the runs' Elapsed from. */
  jobs?: AgentJobApi[];
}) {
  const [selected, setSelected] = useState<number | null>(null);
  const dashboard = (
    <ContextDashboard
      job={{ id: jobId, threadId: 'k' }}
      view={data}
      stats={stats}
      nowMs={Date.parse('2026-10-29T12:00:00Z')}
      selected={selected}
      onSelect={setSelected}
      onOpenPoint={vi.fn()}
      onOpenTurn={vi.fn()}
      statsStatus="ready"
      runUsage={null}
      trendRef={TREND_REF}
    />
  );
  if (!jobs) return dashboard;
  return (
    <ConversationMetricsProvider jobs={jobs} trajectory={NO_TRAJECTORY} getSteps={() => []}>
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

const NEAR_FULL = /of the window used; compaction may follow/;

function notesOf(section: HTMLElement): HTMLElement {
  if (!screen.queryByRole('dialog')) {
    fireEvent.click(within(section).getByRole('button', { name: /^About / }));
  }
  return screen.getByRole('dialog');
}

function openAdvanced(trend: HTMLElement) {
  fireEvent.click(within(trend).getByRole('button', { name: 'Advanced' }));
}

beforeEach(() => {
  vi.mocked(getThreadContextTiming).mockResolvedValue(TIMING);
  vi.mocked(getThreadContextDna).mockImplementation(async (_job, from, to) => ({
    requests: Array.from({ length: to - from + 1 }, (_, i) => ({
      index: from + i,
      span_id: `1:${from + i}`,
      items: [
        ['j1', 'user', 100],
        ...Array.from(
          { length: from + i + 1 },
          (_, k): DnaBandsApi['requests'][number]['items'][number] => [
            `1:${20 + k}:output`,
            'tool_results',
            200,
          ],
        ),
      ],
      folded_tokens: 0,
    })),
    texts_capped: false,
  }));
  vi.mocked(getRequestComposition).mockImplementation(async (_job, spanId) => composition(spanId));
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
    expect(notesOf(timing)).toHaveTextContent('1 call has no recorded length.');
    expect(
      within(timing).getByText('2 executions · 3 tool calls · 1 without a time'),
    ).toBeInTheDocument();
    expect(getThreadContextTiming).toHaveBeenCalledTimes(1);
    expect(within(timing).getByText('Tool runs').closest('li')!.title).toMatch(
      /^Time tool calls ran, as the sandbox measured them, or else from each call to its result/,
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
    expect(overhead.title).toMatch(
      /^Each run’s time before the first thing it recorded and after the last/,
    );
    expect(within(timing).getByText('Tool runs').closest('li')).toHaveTextContent('33%');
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
    const { rerender } = show({ jobId: 'a' });
    rerender(
      <LocaleProvider>
        <Harness key="b" jobId="b" />
      </LocaleProvider>,
    );
    await act(async () => resolveFirst(TIMING));
    expect(screen.queryByText('Tool runs')).not.toBeInTheDocument();
  });

  it('switches the token basis between reported usage and estimated content', async () => {
    show();
    const tokens = card('Token stats');
    expect(within(tokens).getByRole('button', { name: 'Reported' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(tokens).getByText('6K')).toBeInTheDocument();
    expect(within(tokens).getByText('Cache hit 60%')).toBeInTheDocument();

    fireEvent.click(within(tokens).getByRole('button', { name: 'Estimated' }));
    expect(within(tokens).getByRole('button', { name: 'Estimated' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(tokens).getAllByText('1.2K').length).toBeGreaterThan(0);
    expect(within(tokens).queryByText('6K')).not.toBeInTheDocument();
  });

  it('offers duration once a request has a time', async () => {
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
    const pending = new Map<string, (value: RequestCompositionApi) => void>();
    vi.mocked(getRequestComposition).mockImplementation(
      (_job, spanId) => new Promise((resolve) => pending.set(spanId, resolve)),
    );
    show();
    const browser = card('Context browser');
    fireEvent.keyDown(screen.getByRole('group', { name: /Context chart\. Columns: 4\./ }), {
      key: 'ArrowLeft',
    });
    await vi.waitFor(() => expect(pending.has('2:3')).toBe(true));
    await act(async () => pending.get('2:4')?.(composition('2:4')));
    expect(within(browser).queryByText('406')).not.toBeInTheDocument();
    await act(async () => pending.get('2:3')?.(composition('2:3')));
    expect(within(browser).queryByText('306')).toBeInTheDocument();
  });

  it('draws the window card and the browser from one read and one ledger of the request', async () => {
    vi.mocked(getRequestComposition).mockImplementation(async (_job, spanId) =>
      composition(spanId, { prefix: PREFIX, platform: [{ key: 'skill', tokens: 50 }] }),
    );
    show();
    const latest = card('What the agent sees now');
    const browser = card('Context browser');
    const sentence = '3.5K';
    expect(await within(latest).findByText(sentence)).toBeInTheDocument();
    expect(within(browser).getByText(sentence)).toBeInTheDocument();
    expect(
      vi.mocked(getRequestComposition).mock.calls.filter(([, id]) => id === '2:4'),
    ).toHaveLength(1);
    // The bar's key names the largest parts; the browser lists every one.
    for (const label of ['System prompt', 'Tool schemas', 'Tool results']) {
      expect(within(latest).getByText(label)).toBeInTheDocument();
    }
    for (const label of ['System prompt', 'Tool schemas', 'Skills', 'Tool results']) {
      expect(within(browser).getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(within(browser).queryByText('not recorded')).not.toBeInTheDocument();
    fireEvent.click(within(browser).getByRole('button', { name: /Skills/ }));
    expect(within(browser).getByText(/of this is text the platform added/)).toBeInTheDocument();
    expect(within(browser).queryByRole('searchbox')).not.toBeInTheDocument();
  });

  it('reads the newest turn’s request again with each read of the view', async () => {
    // The request meter's measurement reaches the attempt after its requests are listed.
    let measured = false;
    vi.mocked(getRequestComposition).mockImplementation(async (_job, spanId) =>
      composition(spanId, { prefix: measured ? PREFIX : null }),
    );
    const { rerender } = show();
    expect(await within(card('What the agent sees now')).findByText('406')).toBeInTheDocument();
    expect(within(card('Context browser')).getAllByText('not recorded')).toHaveLength(2);

    measured = true;
    rerender(
      <LocaleProvider>
        <Harness data={{ ...view(), generated_at: '2026-10-29T12:00:05Z' }} />
      </LocaleProvider>,
    );
    const latest = card('What the agent sees now');
    expect(await within(latest).findByText('3.4K')).toBeInTheDocument();
    expect(within(card('Context browser')).queryByText('not recorded')).not.toBeInTheDocument();
  });

  it('keeps an earlier turn’s request through a new read of the view, but never a missing one', async () => {
    let stored = false;
    vi.mocked(getRequestComposition).mockImplementation(async (_job, spanId) =>
      spanId === '1:2' && !stored ? null : composition(spanId),
    );
    const reads = (spanId: string) =>
      vi.mocked(getRequestComposition).mock.calls.filter(([, id]) => id === spanId).length;
    const { rerender } = show();
    const chart = () => screen.getByRole('group', { name: /Context chart\. Columns: 4\./ });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    // Request 2, of run 1, before its records could be read.
    expect(
      await within(card('Selected request')).findByText(
        'No recorded composition for this request.',
      ),
    ).toBeInTheDocument();

    stored = true;
    fireEvent.keyDown(chart(), { key: 'ArrowRight' });
    fireEvent.keyDown(chart(), { key: 'ArrowLeft' });
    expect(await within(card('Selected request')).findByText('206')).toBeInTheDocument();

    const before = [reads('1:1'), reads('1:2')];
    await act(async () => {
      rerender(
        <LocaleProvider>
          <Harness data={{ ...view(), generated_at: '2026-10-29T12:00:05Z' }} />
        </LocaleProvider>,
      );
    });
    expect([reads('1:1'), reads('1:2')]).toEqual(before);
    expect(within(card('Selected request')).getByText('206')).toBeVisible();
  });

  it('names the system prompt and tool schemas in the browser when nothing measured them', async () => {
    show();
    const browser = card('Context browser');
    expect(await within(browser).findByText('406')).toBeInTheDocument();
    expect(within(browser).getByText('System prompt')).toBeInTheDocument();
    expect(within(browser).getByText('Tool schemas')).toBeInTheDocument();
    expect(within(browser).getAllByText('not recorded')).toHaveLength(2);
  });

  it('gives a read with nothing recorded the browser’s sentence, not a missing read’s', async () => {
    vi.mocked(getRequestComposition).mockImplementation(async () =>
      requestComposition(point(3), [], {
        reconstructed: { categories: [compositionCategory('user', 0, 0)] },
      }),
    );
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
    expect(within(card('Context browser')).getAllByText('not recorded')).toHaveLength(2);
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

  it('says when the size was not reported, and still shows the window and the parts', async () => {
    const data = endingWith({ prompt_tokens: null, cache_read_tokens: null });
    vi.mocked(getRequestComposition).mockResolvedValue(
      composition('2:4', { request: data.requests[3] }),
    );
    show({ data });
    const now = card('What the agent sees now');
    expect(within(now).getByText('Size not reported')).toBeInTheDocument();
    expect(within(now).getByText('Reported window: 200K')).toBeInTheDocument();
    expect(await within(now).findByText('Tool results')).toBeInTheDocument();
    expect(within(now).queryByText('0')).toBeNull();
    expect(within(now).queryByText(/left in the reported window/)).toBeNull();
    expect(notesOf(now)).toHaveTextContent('did not report how large this request’s input was');
    expect(notesOf(now)).toHaveTextContent('reported no size for the whole request');
    const trend = card('Context trend');
    // In the selected request's strip and in the chart's tip.
    expect(within(trend).getAllByText('Request 4 · run 2 · Size not reported')).toHaveLength(2);
    expect(
      within(trend).getByText('1 without a reported size (gaps in the line)'),
    ).toBeInTheDocument();
  });

  it('keeps the selected request in a strip of the trend card, following the selection', async () => {
    show();
    const trend = card('Context trend');
    const strip = within(trend).getByRole('group', { name: 'Request details' });
    expect(within(strip).getByText('Request 4 · run 2 · 4K')).toBeInTheDocument();
    expect(within(strip).getByText(/0 written · 0 uncached/)).toHaveAttribute(
      'title',
      expect.stringMatching(/billing, not more content/),
    );
    const browser = card('Context browser');
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 3 · run 2 · 3K')).toBeInTheDocument();
    expect(await within(browser).findByText('Request 3 · run 2')).toBeInTheDocument();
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
    // 130 turns of two requests each, so the default window (last 120) hides
    // the early turns.
    const data = view(
      Array.from({ length: 260 }, (_, i) => point(i, { turn_no: 1 + Math.floor(i / 2) })),
    );
    function Jump() {
      const [selected, setSelected] = useState<number | null>(null);
      return (
        <>
          <button type="button" onClick={() => setSelected(4)}>
            jump
          </button>
          <ContextDashboard
            job={{ id: 'j' }}
            view={data}
            nowMs={0}
            selected={selected}
            onSelect={setSelected}
            onOpenPoint={vi.fn()}
            onOpenTurn={vi.fn()}
            stats={null}
            statsStatus="ready"
            runUsage={null}
            trendRef={TREND_REF}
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
    expect(within(strip).getByText('Request 5 · run 3 · 5K')).toBeInTheDocument();
    fireEvent.keyDown(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 130\./ }),
      {
        key: 'ArrowRight',
      },
    );
    // In words for a screen reader, and beside the column that the key chose.
    expect(within(trend).getAllByText(/Run 4 · Requests 2/)).toHaveLength(2);
    expect(within(strip).getByText('Request 8 · run 4 · 8K')).toBeInTheDocument();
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
    // Turn 2's column stands for request 4; going back one request stays on turn 2 but shows
    // request 3 itself.
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 3 · run 2 · 3K')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 2 · Requests 2/)).toBeInTheDocument();
    fireEvent.click(within(browser).getByRole('button', { name: 'Previous request' }));
    expect(within(strip).getByText('Request 2 · run 1 · 2K')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 1 · Requests 2/)).toBeInTheDocument();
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
    show({ data: longView(130) });
    const trend = card('Context trend');
    expect(within(trend).queryByRole('button', { name: 'Earlier' })).not.toBeInTheDocument();
    expect(within(trend).queryByRole('button', { name: 'Later' })).not.toBeInTheDocument();
    expect(within(trend).queryByRole('button', { name: 'All' })).not.toBeInTheDocument();
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    const overview = within(trend).getByRole('button', { name: 'Overview' });
    openAdvanced(trend);
    const adaptive = within(trend).getByRole('button', { name: 'Adaptive' });
    expect(overview).toHaveAttribute('aria-pressed', 'false');
    expect(adaptive).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(adaptive);
    expect(adaptive).toHaveAttribute('aria-pressed', 'true');
    expect(overview).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(adaptive);
    expect(adaptive).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(overview);
    expect(overview).toHaveAttribute('aria-pressed', 'true');
    expect(adaptive).toHaveAttribute('aria-pressed', 'false');
    expect(within(trend).getByText('Showing 1–130 of 130')).toBeInTheDocument();
    expect(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 130\./ }),
    ).toBeInTheDocument();
    expect(within(trend).getByRole('button', { name: 'DNA' })).toBeDisabled();
    expect(within(trend).getByRole('button', { name: 'Adaptive' })).toBeDisabled();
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
    await act(async () => undefined);
    expect(getThreadContextDna).toHaveBeenCalledTimes(1);
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByText('Showing 1–4 of 4')).toBeInTheDocument();
  });

  it('keeps the saved range through repeated refreshes and mode changes after an append', () => {
    const { rerender } = show({ data: longView(130) });
    const trend = card('Context trend');
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    rerender(
      <LocaleProvider>
        <Harness data={longView(135)} />
      </LocaleProvider>,
    );
    expect(within(trend).getByText('Showing 1–135 of 135')).toBeInTheDocument();
    // A refresh rebuilds equal data as fresh objects without changing which request is selected.
    rerender(
      <LocaleProvider>
        <Harness data={longView(135)} />
      </LocaleProvider>,
    );
    openAdvanced(trend);
    fireEvent.click(within(trend).getByRole('button', { name: 'Delta' }));
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    expect(within(trend).getByText('Showing 11–130 of 135')).toBeInTheDocument();
  });

  it('translates, but does not move, the saved range on a granularity change after append', () => {
    const { rerender } = show({ data: longView(130) });
    const trend = card('Context trend');
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Overview' }));
    rerender(
      <LocaleProvider>
        <Harness data={longView(135)} />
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
        <Harness key="other" />
      </LocaleProvider>,
    );
    expect(within(card('Context trend')).getByRole('button', { name: 'Overview' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });

  it('restores the range around a request selected outside the trend while Overview is on', async () => {
    const data = longView(130);
    function Jump() {
      const [selected, setSelected] = useState<number | null>(null);
      return (
        <>
          <button type="button" onClick={() => setSelected(2)}>
            jump
          </button>
          <ContextDashboard
            job={{ id: 'j' }}
            view={data}
            nowMs={0}
            selected={selected}
            onSelect={setSelected}
            onOpenPoint={vi.fn()}
            onOpenTurn={vi.fn()}
            stats={null}
            statsStatus="ready"
            runUsage={null}
            trendRef={TREND_REF}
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
    expect(within(trend).getByText('Request 3 · run 1 · 3K')).toBeInTheDocument();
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
    expect(within(trend).getByRole('button', { name: 'Run' })).toBeInTheDocument();
    expect(within(trend).getByRole('button', { name: 'Overview' })).toBeInTheDocument();
    fireEvent.click(advanced);
    expect(advanced).toHaveAttribute('aria-expanded', 'true');
    const views = document.getElementById(advanced.getAttribute('aria-controls')!)!;
    expect(within(views).getByRole('button', { name: 'Delta' })).toBeInTheDocument();
    expect(within(trend).queryByRole('group', { name: 'Advanced' })).not.toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Delta' }));
    fireEvent.click(advanced);
    expect(within(trend).getByRole('button', { name: 'Advanced (1 on)' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(within(trend).queryByRole('button', { name: 'Delta' })).not.toBeInTheDocument();
    expect(within(trend).getByText(/run 2 · observed \+1K/)).toBeInTheDocument();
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
    show({ data: endingWith({ prompt_tokens: 150_000 }) });
    const latest = card('What the agent sees now');
    // The conversation may not continue, so both notes say what follows if it does.
    expect(within(latest).getByText(NEAR_FULL)).toHaveTextContent(/^75%/);
    expect(notesOf(latest)).toHaveTextContent(
      /Next request\. If the conversation continues, it sends these parts again, with this request’s reply/,
    );
    expect(notesOf(latest)).toHaveTextContent(
      /75% of the reported window is in use\. If the conversation continues, the agent may compact it/,
    );
    fireEvent.keyDown(screen.getByRole('group', { name: /Context chart\. Columns: 4\./ }), {
      key: 'ArrowLeft',
    });
    const selected = card('Selected request');
    expect(notesOf(selected)).not.toHaveTextContent('Next request.');
    expect(within(selected).queryByText(NEAR_FULL)).not.toBeInTheDocument();
    const title = within(selected).getByRole('heading');
    const said = vi.fn(() => title.textContent);
    title.addEventListener('focus', said);
    fireEvent.click(within(selected).getByRole('button', { name: 'Show the latest request' }));
    // The button has gone. The title has the focus, and says what is shown now when it gets it.
    expect(title).toHaveFocus();
    expect(said).toHaveReturnedWith('What the agent sees now');
    expect(within(card('Context browser')).getByText('Request 4 · run 2')).toBeInTheDocument();
  });

  it('warns from exactly 70% of the window, and not just under it', () => {
    // 140K of 200K is the threshold itself.
    show({ data: endingWith({ prompt_tokens: 140_000 }) });
    expect(screen.getByText(NEAR_FULL)).toHaveTextContent(/^70%/);
    cleanup();
    // One token under it rounds to 70% but is below the share: no warning.
    show({ data: endingWith({ prompt_tokens: 139_999 }) });
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    expect(notesOf(card('What the agent sees now'))).toHaveTextContent('Next request.');
  });

  it('warns of a compaction only from 70% of a reported window, and not after one', () => {
    show();
    expect(notesOf(card('What the agent sees now'))).toHaveTextContent('Next request.');
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    cleanup();
    show({ data: endingWith({ prompt_tokens: 150_000, context_window: null }) });
    expect(screen.queryByText(NEAR_FULL)).not.toBeInTheDocument();
    cleanup();
    const compacted = endingWith({ prompt_tokens: 190_000 });
    show({ data: { ...compacted, latest: { ...compacted.latest!, compacted_after: true } } });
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
    expect(within(browser).getByText('The text is not stored.')).toBeInTheDocument();
    expect(notesOf(browser)).toHaveTextContent(/nothing measured it for these runs/);
    cleanup();
    const prefix = { ...PREFIX, system_chars: 6800, system_tokens: 1700 };
    vi.mocked(getRequestComposition).mockImplementation(async (_job, spanId) =>
      composition(spanId, { prefix }),
    );
    show();
    browser = card('Context browser');
    row = await within(browser).findByRole('button', { name: /System prompt/ });
    expect(row).toHaveTextContent('1.7K');
    fireEvent.click(row);
    expect(
      within(browser).getByText('6,800 characters in one part. The text is not stored.'),
    ).toBeInTheDocument();
  });

  it('answers in Chinese', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    show();
    expect(await screen.findByRole('heading', { name: '上下文趋势' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '上下文浏览器' })).toBeInTheDocument();
  });
});
