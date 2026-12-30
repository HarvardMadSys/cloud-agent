// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentFileActivity,
  getAgentFileOperations,
  getAgentThreadContext,
  getEventContent,
  getRequestComposition,
  getThreadContextCommands,
  getThreadContextDna,
  getThreadContextTiming,
  type ContextPointApi,
  type RequestCompositionApi,
  type ThreadContextApi,
} from '@/lib/api/agents';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';
import { ContextView } from './ContextView';
import { ThreadContextProvider } from './threadContextData';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentThreadContext: vi.fn(),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getRequestComposition: vi.fn(),
  getEventContent: vi.fn(),
  getThreadContextTiming: vi.fn(),
  getThreadContextDna: vi.fn(),
  getThreadContextCommands: vi.fn(),
  getAgentFileActivity: vi.fn().mockResolvedValue(null),
  getAgentFileOperations: vi.fn().mockResolvedValue(null),
}));

function point(
  index: number,
  prompt: number,
  overrides: Partial<ContextPointApi> = {},
): ContextPointApi {
  return {
    index,
    job_id: index < 2 ? 'j1' : 'j2',
    turn_no: index < 2 ? 1 : 2,
    attempt_id: index < 2 ? 1 : 2,
    seq: index + 1,
    event_id: 500 + index,
    at: '2026-10-15T11:00:00Z',
    prompt_tokens: prompt,
    cache_read_tokens: 1000,
    cache_write_tokens: 0,
    uncached_input_tokens: 10,
    output_tokens: 20,
    context_window: null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
    categories: null,
    step_ms: null,
    usage_id: null,
    ...overrides,
  };
}

function view(overrides: Partial<ThreadContextApi> = {}): ThreadContextApi {
  const requests = [
    point(0, 1_010),
    point(1, 60_010, { delta_tokens: 59_000 }),
    point(2, 8_010, { delta_tokens: -52_000, after_compaction: true }),
    point(3, 2_010, { delta_tokens: -6_000 }),
  ];
  return {
    thread_id: 't1',
    generated_at: '2026-10-15T12:00:00Z',
    latest: { point: requests[3], compacted_after: false, turn_active: false },
    peak: requests[1],
    turns: [
      {
        job_id: 'j1',
        turn_no: 1,
        state: 'succeeded',
        requests: 2,
      },
      {
        job_id: 'j2',
        turn_no: 2,
        state: 'succeeded',
        requests: 2,
      },
    ],
    requests,
    compactions: [
      {
        job_id: 'j2',
        turn_no: 2,
        attempt_id: 2,
        seq: 1,
        event_id: 777,
        at: '2026-10-15T11:30:00Z',
        source: 'claude_compact_boundary',
        trigger: 'auto',
        pre_tokens: 60_000,
        post_tokens: null,
        completed: true,
        observed_before: 60_010,
        observed_after: 8_010,
      },
    ],
    coverage: {
      attempts_observed: 2,
      main_requests: 4,
      subagent_requests: 3,
    },
    category_keys: [],
    tokens: null,
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    ...overrides,
  };
}

type ContextJob = ComponentProps<typeof ContextView>['job'];

const JOB: ContextJob = { id: 'j2', threadId: 'j2', state: 'done', conversationState: 'idle' };

function noop() {}

function Page(props: ComponentProps<typeof ContextView>) {
  return (
    <ThreadContextProvider job={props.job} onOpen={noop}>
      <ContextView {...props} />
    </ThreadContextProvider>
  );
}

function show(onOpenPoint = vi.fn(), onOpenTurn = vi.fn()) {
  render(
    <LocaleProvider>
      <Page job={JOB} onOpenPoint={onOpenPoint} onOpenTurn={onOpenTurn} />
    </LocaleProvider>,
  );
  return { onOpenPoint, onOpenTurn };
}

async function fact(label: string): Promise<HTMLElement> {
  const name = await screen.findByText(label, { selector: 'dt' });
  return name.parentElement!;
}

function composition(
  eventId: number,
  overrides: Partial<RequestCompositionApi> = {},
): RequestCompositionApi {
  const request = view().requests.find((p) => p.event_id === eventId)!;
  return {
    request,
    runtime: 'claude-code',
    native: {
      status: 'ok',
      token_basis: 'names_only',
      categories: [
        { key: 'tool_definitions', tokens: null, entries: 2, exposed: true },
        { key: 'mcp_tools', tokens: null, entries: 1, exposed: true },
        { key: 'system_prompt', tokens: null, exposed: false },
      ],
      entries: [
        { category: 'tool_definitions', label: 'Bash', tokens: null },
        {
          category: 'mcp_tools',
          label: 'mcp__github__search_code',
          source: 'github',
          tokens: null,
        },
      ],
      entries_omitted: 0,
      mcp_servers: [{ name: 'github', status: 'connected' }],
    },
    native_relation: { requests_before: 1, compacted_since: true },
    native_status: 'ok',
    prefix: null,
    platform: [],
    reconstructed: {
      categories: [
        { key: 'user_messages', entries: 1, chars: 8, tokens: 6, truncated_entries: 0 },
        { key: 'tool_results', entries: 1, chars: 4000, tokens: 1000, truncated_entries: 1 },
      ],
      entries: [
        {
          category: 'tool_results',
          label: 'Bash',
          event_id: 777,
          job_id: 'j2',
          turn_no: 2,
          chars: 4000,
          tokens: 1000,
          truncated: true,
          preview: 'line line line',
        },
        {
          category: 'user_messages',
          label: 'prompt',
          event_id: null,
          job_id: 'j2',
          turn_no: 2,
          chars: 8,
          tokens: 6,
          preview: '继续 continue',
          truncated: false,
        },
      ],
      entries_omitted: 0,
      boundary: {
        turn_no: 2,
      },
      excluded: {
        compacted: 6,
        superseded_attempts: 0,
        subagent: 1,
        this_request_output: 0,
      },
      copied_turns: 0,
      events_capped: false,
    },
    ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(getAgentThreadContext).mockResolvedValue(view());
  vi.mocked(getThreadContextTiming).mockResolvedValue(null);
  vi.mocked(getThreadContextDna).mockResolvedValue(null);
  vi.mocked(getThreadContextCommands).mockResolvedValue({
    generated_at: '2026-10-30T09:00:00Z',
    slow_cutoff_ms: 10_000,
    summary: {
      total: 0,
      settled: 0,
      failed: 0,
      failure_rate: null,
      cumulative_ms: 0,
      durations_known: 0,
      durations_missing: 0,
      running: 0,
      unknown: 0,
      duration_basis: 'recorded',
      background: 0,
    },
    coverage: {
      executions_total: 0,
      executions_covered: 0,
      truncated: false,
      copied_jobs_excluded: 0,
      unsupported_runtimes: [],
      results_partial: false,
    },
    counts: { all: 0, failed: 0, slow: 0, background: 0 },
    attention: { slowest: null, failing: null, repeats: null, background: 0 },
    programs: [],
    executions: [],
    page: { total: 0, next_cursor: null },
    program: null,
  });
  vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
    composition(eventId),
  );
  // resetAllMocks() drops every implementation, so this section's read is restored too.
  vi.mocked(getAgentFileActivity).mockResolvedValue(null);
  vi.mocked(getAgentFileOperations).mockResolvedValue(null);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  window.localStorage.clear();
});

async function openDiagnostics() {
  fireEvent.click(await screen.findByRole('button', { name: /Diagnostics/ }));
}

function card(title: string): HTMLElement {
  return screen.getByRole('heading', { name: title }).closest('section')!;
}

function trendGroup(): HTMLElement {
  return screen.getByRole('group', { name: /Context chart\. Columns: \d+\./ });
}

function strip(): HTMLElement {
  return screen.getByRole('group', { name: 'Request details' });
}

/** The (i) beside the heading of what the CLI listed. */
const ABOUT_ACCOUNT = 'About The CLI’s own account';

describe('ContextView', () => {
  it('reads top to bottom: window, counts, trend and browser, tokens and time, Diagnostics', async () => {
    show();
    await screen.findByText('Context browser');
    const order = [
      'What the agent sees now',
      'Context trend',
      'Context browser',
      'Token stats',
      'Timing stats',
      /Diagnostics/,
    ].map((name) => screen.getByRole('heading', { name }));
    for (let i = 1; i < order.length; i += 1) {
      expect(order[i - 1].compareDocumentPosition(order[i])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    }
    const requests = await fact('Model requests');
    expect(order[0].compareDocumentPosition(requests)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(requests.compareDocumentPosition(order[1])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(within(requests.parentElement!).getAllByRole('term')).toHaveLength(4);
    expect(screen.queryByRole('heading', { name: 'Context events' })).not.toBeInTheDocument();
    expect(getThreadContextCommands).not.toHaveBeenCalled();
    expect(getAgentFileActivity).not.toHaveBeenCalled();

    // The latest request is named as observed, never as the live window.
    const latest = card('What the agent sees now');
    expect(within(latest).getByText('2K')).toBeInTheDocument();
    // No window reported: no share, and no 0%.
    expect(within(latest).getByText('Window not reported')).toBeInTheDocument();
    expect(within(latest).getByText('2K').closest('p')).not.toHaveTextContent('%');
    expect(screen.queryByText('Latest request', { selector: 'dt' })).not.toBeInTheDocument();
    expect(within(requests).getByText('4')).toBeInTheDocument();
    expect(
      within(requests).getByText('3 more by subagents, in their own contexts'),
    ).toBeInTheDocument();
    const largest = await fact('Largest request');
    expect(within(largest).getByText('60K')).toBeInTheDocument();
    expect(within(largest).getByText('Run 1')).toBeInTheDocument();

    expect(await screen.findByText(/Reported input: 2K/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: ABOUT_ACCOUNT }));
    expect(screen.getByRole('dialog', { name: ABOUT_ACCOUNT })).toHaveTextContent(
      /^Named by Claude Code when run \d+ started\..*the platform does not ask for them\.$/,
    );
    expect(screen.getByText('MCP servers: github (connected)')).toBeInTheDocument();
    expect(screen.getByText('2 named')).toBeInTheDocument();
    // Named by the CLI as not exposed, and listed by the browser as not recorded.
    expect(screen.getAllByText('System prompt')).toHaveLength(2);
    expect(screen.getByText('Not exposed by this CLI')).toBeInTheDocument();
    expect(screen.queryByText(/in context, per the CLI/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Context browser' }));
    expect(screen.getByRole('dialog', { name: 'About Context browser' })).toHaveTextContent(
      /What the CLI adds itself, such as its instructions, is not here/,
    );
    expect(screen.getByText('Starts after the compaction in run 2.')).toBeInTheDocument();
    expect(screen.getByText('Before the compaction: 6')).toBeInTheDocument();
    expect(screen.getByText('In subagents’ own contexts: 1')).toBeInTheDocument();
    // An open part says which of its items were stored clipped.
    fireEvent.click(
      within(card('Context browser')).getAllByRole('button', { name: /^Tool results/ })[0],
    );
    expect(within(card('Context browser')).getByText('1 stored clipped')).toBeInTheDocument();
  });

  it('shows a reported window as a share of it', async () => {
    const data = view();
    const reported = { ...data.latest!.point, context_window: 200_000 };
    data.requests = [...data.requests.slice(0, 3), reported];
    data.latest = { ...data.latest!, point: reported };
    vi.mocked(getAgentThreadContext).mockResolvedValue(data);
    show();
    const latest = await vi.waitFor(() => card('What the agent sees now'));
    expect(within(latest).getByText('1.0%')).toBeInTheDocument();
    expect(within(latest).getByText('198K left in the reported window')).toBeInTheDocument();
  });

  it('warns once when a compaction came after the latest observation', async () => {
    const data = view();
    data.latest = { ...data.latest!, compacted_after: true };
    vi.mocked(getAgentThreadContext).mockResolvedValue(data);
    show();
    expect(await screen.findAllByText('Compacted since; it now holds less.')).toHaveLength(1);
  });

  it('marks only reported compactions on the trend, and calls a later drop a drop', async () => {
    show();
    await screen.findByText('Context browser');
    const trend = card('Context trend');
    // One reported compaction, one marker, at request 3; request 4's drop has none.
    expect(trend.querySelectorAll('path.fill-context-summary')).toHaveLength(1);
    expect(within(strip()).getByText('Request 4 · run 2 · 2K')).toBeInTheDocument();
    expect(within(strip()).getByText(/−6K from the previous request/)).toBeInTheDocument();
    expect(within(strip()).queryByText(/after a compaction/)).not.toBeInTheDocument();
    fireEvent.keyDown(trendGroup(), { key: 'ArrowLeft' });
    expect(within(strip()).getByText('Request 3 · run 2 · 8K')).toBeInTheDocument();
    expect(within(strip()).getByText(/−52K from the previous request/)).toBeInTheDocument();
    expect(within(strip()).getByText(/after a compaction/)).toBeInTheDocument();
    fireEvent.click(within(trend).getByRole('button', { name: 'Advanced' }));
    fireEvent.click(within(trend).getByRole('button', { name: 'Delta' }));
    expect(within(trend).getByRole('button', { name: 'Delta' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(trend).getByText(/run 2 · observed −52K/)).toBeInTheDocument();
  });

  it('lists the compaction once in the events and selects its request on the trend', async () => {
    const { onOpenPoint } = show();
    await openDiagnostics();
    const events = await vi.waitFor(() => card('Context events'));
    const filters = within(events).getByRole('group', { name: 'Show events of one kind' });
    // The compaction is in the view's record, not in its events.
    expect(within(filters).getByRole('button', { name: /Compactions 1/ })).toBeInTheDocument();
    const rows = within(events).getAllByRole('listitem');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('Trigger: Automatic');
    expect(rows[0]).toHaveTextContent('The CLI reported 60K tokens before');
    expect(rows[0]).toHaveTextContent('Requests observed around it: 60K → 8K');

    fireEvent.click(within(rows[0]).getByRole('button', { name: 'Show in trend' }));
    expect(within(strip()).getByText('Request 3 · run 2 · 8K')).toBeInTheDocument();
    expect(
      await within(card('Context browser')).findByText('Request 3 · run 2'),
    ).toBeInTheDocument();
    expect(card('Selected request')).toBeInTheDocument();
    fireEvent.click(within(rows[0]).getByRole('button', { name: 'Open step' }));
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, eventId: 777 });
  });

  it.each([
    { reduced: false, behavior: 'smooth' },
    { reduced: true, behavior: 'auto' },
  ])('brings the trend into view by $behavior scrolling', async ({ reduced, behavior }) => {
    show();
    await openDiagnostics();
    const [row] = within(await vi.waitFor(() => card('Context events'))).getAllByRole('listitem');
    const scroll = vi.fn();
    vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
    Object.assign(HTMLElement.prototype, {
      animate: () => ({ finished: new Promise(() => {}), cancel: () => {} }),
      scrollIntoView: scroll,
    });
    try {
      fireEvent.click(within(row!).getByRole('button', { name: 'Show in trend' }));
    } finally {
      vi.unstubAllGlobals();
      Reflect.deleteProperty(HTMLElement.prototype, 'animate');
      Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView');
    }
    expect(scroll).toHaveBeenCalledWith({ block: 'nearest', behavior });
  });

  it('links a compaction to its turn column when its request is not the turn’s last', async () => {
    const data = view();
    // 130 turns of two requests each: request 5 is turn 3's first, and the
    // default window of 120 turn columns would not show turn 3.
    data.requests = Array.from({ length: 260 }, (_, i) =>
      point(i, 1_000 + i * 10, {
        job_id: `t${1 + Math.floor(i / 2)}`,
        turn_no: 1 + Math.floor(i / 2),
        attempt_id: 1 + Math.floor(i / 2),
        seq: i + 1,
        event_id: 500 + i,
      }),
    );
    data.latest = { ...data.latest!, point: data.requests[259] };
    data.peak = data.requests[259];
    data.events = [];
    data.event_counts = { ...data.event_counts, compaction: 1 };
    data.compactions = [
      {
        job_id: 't3',
        turn_no: 3,
        attempt_id: 3,
        seq: 4,
        event_id: 900,
        at: '2026-10-15T11:30:00Z',
        source: 'cli_compact_boundary',
        trigger: 'auto',
        pre_tokens: 90_000,
        post_tokens: 9_000,
        completed: true,
        observed_before: 1_040,
        observed_after: 1_040,
      },
    ];
    vi.mocked(getAgentThreadContext).mockResolvedValue(data);
    vi.mocked(getRequestComposition).mockResolvedValue(null);
    show();
    const trend = await vi.waitFor(() => card('Context trend'));
    fireEvent.click(within(trend).getByRole('button', { name: 'Run' }));
    expect(within(trend).getByText('Showing 11–130 of 130')).toBeInTheDocument();
    await openDiagnostics();
    const events = card('Context events');
    fireEvent.click(await within(events).findByRole('button', { name: 'Show in trend' }));
    // The containing turn column comes into view; the strip and browser keep request 5 itself.
    expect(within(trend).getByText('Showing 3–122 of 130')).toBeInTheDocument();
    expect(within(trend).getByText(/Run 3 · Requests 2/)).toBeInTheDocument();
    const strip = within(trend).getByRole('group', { name: 'Request details' });
    expect(within(strip).getByText('Request 5 · run 3 · 1K')).toBeInTheDocument();
    expect(
      await within(card('Context browser')).findByText('Request 5 · run 3'),
    ).toBeInTheDocument();
    fireEvent.keyDown(
      within(trend).getByRole('group', { name: /Context chart\. Columns: 130\./ }),
      {
        key: 'ArrowRight',
      },
    );
    expect(within(strip).getByText('Request 8 · run 4 · 1.1K')).toBeInTheDocument();
  });

  it('opens the selected request’s step and turn from the strip under the trend', async () => {
    const { onOpenPoint, onOpenTurn } = show();
    await screen.findByText('Context browser');
    const trend = card('Context trend');
    expect(trend).toContainElement(strip());
    fireEvent.click(within(strip()).getByRole('button', { name: 'Open step' }));
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, eventId: 503 });
    fireEvent.keyDown(trendGroup(), { key: 'ArrowLeft' });
    fireEvent.keyDown(trendGroup(), { key: 'ArrowLeft' });
    fireEvent.click(within(strip()).getByRole('button', { name: 'Open run' }));
    expect(onOpenTurn).toHaveBeenLastCalledWith('j1', 1);
  });

  it('is honestly empty for a conversation without request sizes', async () => {
    vi.mocked(getAgentThreadContext).mockResolvedValue(
      view({
        requests: [],
        latest: null,
        peak: null,
        compactions: [],
        coverage: { ...view().coverage, attempts_observed: 0, main_requests: 0 },
      }),
    );
    show();
    expect(
      (await screen.findAllByText('No model request sizes are recorded for this task.')).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/%/, { selector: 'b' })).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Request details' })).not.toBeInTheDocument();
    // Nothing observed: the counts are unknown, not zero.
    expect(within(await fact('Model requests')).getByText('—')).toBeInTheDocument();
    expect(within(await fact('Largest request')).getByText('—')).toBeInTheDocument();
    await openDiagnostics();
    expect(screen.getByText('No context events are recorded for this task.')).toBeInTheDocument();
  });

  it('says so when the conversation is not the reader’s', async () => {
    vi.mocked(getAgentThreadContext).mockResolvedValue(null);
    show();
    expect(await screen.findByText('This task has no context to show.')).toBeInTheDocument();
  });

  it('reads the composition of the selected request, the newest by default', async () => {
    show();
    expect(await screen.findByText('Context browser')).toBeInTheDocument();
    expect(await screen.findByText('Request 4 · run 2')).toBeInTheDocument();
    expect(getRequestComposition).toHaveBeenCalledWith('j2', 503, expect.anything());
    expect(getRequestComposition).toHaveBeenCalledWith('j2', 502, expect.anything());
    for (let i = 0; i < 3; i += 1) fireEvent.keyDown(trendGroup(), { key: 'ArrowLeft' });
    await vi.waitFor(() =>
      expect(getRequestComposition).toHaveBeenCalledWith('j2', 500, expect.anything()),
    );
  });

  it('filters the reconstruction by category, expands an item into its stored text and opens its step or turn', async () => {
    vi.mocked(getEventContent).mockResolvedValue({
      event_id: 777,
      event_type: 'tool_result',
      phase: null,
      offset: 0,
      text: '中文 output',
      total_chars: 9,
      truncated: true,
      next_offset: null,
    });
    const { onOpenPoint, onOpenTurn } = show();
    const row = await screen.findByRole('button', { name: /Tool results/, expanded: false });
    expect(row).toHaveTextContent('1K');
    expect(screen.queryByText('line line line')).not.toBeInTheDocument();
    fireEvent.click(row);
    expect(screen.queryByText('继续 continue')).not.toBeInTheDocument();
    expect(screen.getByText('line line line')).toBeInTheDocument();
    expect(screen.getAllByText('not recorded').length).toBeGreaterThan(0);
    fireEvent.click(await screen.findByRole('button', { name: 'Show content' }));
    expect(await screen.findByText('中文 output')).toBeInTheDocument();
    expect(getEventContent).toHaveBeenCalledWith('j2', 777, 0);
    expect(screen.getByText(/This is the clipped preview the platform stored/)).toBeInTheDocument();
    const steps = screen.getAllByRole('button', { name: 'Open step' });
    fireEvent.click(steps[steps.length - 1]);
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, eventId: 777 });
    const turns = screen.getAllByRole('button', { name: 'Open run' });
    fireEvent.click(turns[turns.length - 1]);
    expect(onOpenTurn).toHaveBeenLastCalledWith('j2', 2);
  });

  it('says why there is no CLI account, without inventing one', async () => {
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
      composition(eventId, { native: null, native_relation: null, native_status: 'not_collected' }),
    );
    show();
    expect(await screen.findByText('Not read for this run.')).toBeInTheDocument();
    for (const [status, text] of [
      ['not_settled', /retried, failed or was cancelled first/],
      ['pending', 'Not read yet.'],
    ] as const) {
      vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
        composition(eventId, { native: null, native_relation: null, native_status: status }),
      );
      cleanup();
      show();
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
    vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
      composition(eventId, {
        runtime: 'codex',
        native: null,
        native_relation: null,
        native_status: 'not_offered',
      }),
    );
    cleanup();
    show();
    expect(
      await screen.findByText('codex does not let the platform read its context.'),
    ).toBeInTheDocument();
  });

  it('says when a read at the turn start came before this request', async () => {
    const read = (relation: RequestCompositionApi['native_relation']) =>
      vi.mocked(getRequestComposition).mockImplementation(async (_job, eventId) =>
        composition(eventId, {
          runtime: 'opencode',
          native: {
            status: 'ok',
            token_basis: 'chars_cjk_v1',
            categories: [
              { key: 'user_messages', tokens: 13, entries: 1, exposed: true },
              { key: 'system_prompt', tokens: null, exposed: false },
            ],
            entries: [],
          },
          native_relation: relation,
        }),
      );
    read({ requests_before: 0, compacted_since: false });
    show();
    fireEvent.click(await screen.findByRole('button', { name: ABOUT_ACCOUNT }));
    expect(
      screen.getByText(
        /^Read when run \d+ started: what this request was sent with, as the CLI’s server listed it\. Sizes estimated from the text the CLI listed\.$/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('Not exposed by this CLI')).toBeInTheDocument();
    read({ requests_before: 2, compacted_since: true });
    cleanup();
    show();
    fireEvent.click(await screen.findByRole('button', { name: ABOUT_ACCOUNT }));
    expect(
      screen.getByText(
        /before this request\. Requests of this run since then: 2; what they added is not in it\. A compaction later in this run replaced part of what is listed here\./,
      ),
    ).toBeInTheDocument();
  });
});

// A change of language re-renders the view from what it holds; it reads nothing and keeps an error
// on screen.
describe('ContextView through a change of language', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  function showSwitchable() {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <Page job={JOB} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </LocaleProvider>,
    );
  }

  async function settle() {
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
  }

  async function switchToChinese() {
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await settle();
  }

  const reads = () =>
    [
      getAgentThreadContext,
      getThreadContextCommands,
      getThreadContextTiming,
      getThreadContextDna,
      getRequestComposition,
      getAgentFileActivity,
      getAgentFileOperations,
    ].map((read) => vi.mocked(read).mock.calls.length);

  it('changes language in place, without reading anything again', async () => {
    showSwitchable();
    await openDiagnostics();
    await screen.findByText('No commands are recorded for this task yet.');
    await settle();
    const before = reads();

    await switchToChinese();

    expect(reads()).toEqual(before);
    expect(screen.getByRole('heading', { name: '上下文浏览器' })).toBeInTheDocument();
    expect(screen.getByText('本任务还没有记录到命令执行。')).toBeInTheDocument();
  });

  it('says a failure with no words of its own once, in either language', async () => {
    // Not an Error, so the view words the failure with its heading's sentence.
    vi.mocked(getAgentThreadContext).mockRejectedValueOnce('offline');
    showSwitchable();
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe('Could not load this task’s context.Retry');

    await switchToChinese();

    expect(screen.getByRole('alert').textContent).toBe('无法加载这个任务的上下文。重试');
  });
});
