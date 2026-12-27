// @vitest-environment jsdom
// The two compact cards the layout cleanup had to keep, in the merged page:
// Command Executions from #1072 and File Activity from #1073 below the events,
// with the page's navigation callbacks and the running-turn refresh intact.

import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentFileActivity,
  getAgentFileOperations,
  getAgentThreadContext,
  getRequestComposition,
  getThreadContextCommands,
  getThreadContextDna,
  getThreadContextTiming,
  type ContextPointApi,
  type FileActivityApi,
  type FileOperationsPageApi,
  type ThreadCommandsApi,
  type ThreadContextApi,
} from '@/lib/api/agents';
import { ContextView } from './ContextView';
import { ThreadContextProvider } from './threadContextData';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentThreadContext: vi.fn(),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getRequestComposition: vi.fn().mockResolvedValue(null),
  getEventContent: vi.fn(),
  getThreadContextTiming: vi.fn().mockResolvedValue(null),
  getThreadContextDna: vi.fn().mockResolvedValue(null),
  getThreadContextCommands: vi.fn(),
  getAgentFileActivity: vi.fn(),
  getAgentFileOperations: vi.fn(),
}));

function point(index: number, overrides: Partial<ContextPointApi> = {}): ContextPointApi {
  return {
    index,
    job_id: index < 2 ? 'j1' : 'j2',
    turn_no: index < 2 ? 1 : 2,
    attempt_id: index < 2 ? 1 : 2,
    seq: index + 1,
    event_id: 500 + index,
    at: '2026-10-15T11:00:00Z',
    prompt_tokens: 1_010 + index,
    cache_read_tokens: 1_000,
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

function view(): ThreadContextApi {
  const requests = [point(0), point(1), point(2), point(3)];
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
    compactions: [],
    coverage: {
      attempts_observed: 2,
      main_requests: 4,
      subagent_requests: 0,
    },
    category_keys: [],
    tokens: null,
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
  };
}

function commandsPage(): ThreadCommandsApi {
  const base = {
    job_id: 'j1',
    turn_no: 1,
    attempt_id: 1,
    attempt_no: 1,
    runtime: 'claude-code',
    tool: 'Bash',
    command_truncated: false,
    cwd: '/work',
    tool_error: false,
    background: false,
    superseded: false,
    duration_ms: 1_200,
    duration_basis: 'recorded',
    at: '2026-10-31T09:00:00Z',
    output_preview: 'ok',
    output_chars: 2,
    output_truncated: false,
  } as const;
  return {
    generated_at: '2026-10-30T09:00:00Z',
    slow_cutoff_ms: 10_000,
    summary: {
      total: 2,
      settled: 2,
      failed: 1,
      failure_rate: 0.5,
      cumulative_ms: 3_000,
      durations_known: 2,
      durations_missing: 0,
      running: 0,
      unknown: 0,
      duration_basis: 'recorded',
      background: 0,
    },
    coverage: {
      executions_total: 2,
      executions_covered: 2,
      truncated: false,
      copied_jobs_excluded: 0,
      unsupported_runtimes: [],
      results_partial: false,
    },
    counts: { all: 2, failed: 1, slow: 0, background: 0 },
    attention: { slowest: null, failing: null, repeats: null, background: 0 },
    programs: [],
    executions: [
      {
        ...base,
        id: '1:c1',
        command: 'pytest -q',
        status: 'completed',
        exit_code: 0,
        event_id: 601,
        result_event_id: 602,
        program: 'pytest',
      },
      {
        ...base,
        id: '1:c2',
        job_id: 'j2',
        turn_no: 2,
        command: 'make build',
        status: 'failed',
        exit_code: 2,
        tool_error: true,
        duration_ms: 1_800,
        at: '2026-10-31T09:05:00Z',
        output_preview: 'boom',
        output_chars: 4,
        event_id: 603,
        result_event_id: 604,
        program: 'make',
      },
    ],
    page: { total: 2, next_cursor: null },
    program: null,
  };
}

function filesPage(): FileActivityApi {
  return {
    generated_at: '2026-10-31T09:00:00Z',
    totals: {
      files: 1,
      added: 4,
      removed: 1,
      added_unknown_files: 0,
      removed_unknown_files: 0,
      unknown_path_operations: 0,
      incomplete_changes: 0,
      search_unknown_scope: 0,
    },
    filter_counts: { all: 1, read: 0, written: 1, searched: 0, images: 0 },
    coverage: {
      turns: 2,
      attempts: 2,
      events_scanned: 12,
      events_capped: false,
    },
    files: [
      {
        path: '/workspace/a.ts',
        name: 'a.ts',
        type_label: 'TS',
        file_kind: 'code',
        reads: 0,
        writes: 1,
        searches: 0,
        images: 0,
        failed: 0,
        pending: 0,
        not_recorded: 0,
        added: 4,
        removed: 1,
        added_unknown_ops: 0,
        removed_unknown_ops: 0,
        operations: 1,
        last_at: '2026-10-31T09:00:00Z',
      },
    ],
    next_cursor: null,
  };
}

function operationsPage(): FileOperationsPageApi {
  return {
    total: 1,
    operations: [
      {
        call_id: 'call-1',
        event_id: 9,
        result_event_id: 10,
        attempt_id: 2,
        attempt_no: 1,
        job_id: 'j2',
        turn_no: 2,
        at: '2026-10-31T09:00:00Z',
        tool: 'Write',
        action: 'write',
        kind: 'write',
        status: 'succeeded',
        path: '/workspace/a.ts',
        path_basis: 'cwd_relative',
        added: 4,
        removed: 1,
        patch_index: null,
        patch_files: null,
        renamed_to: null,
        subagent: false,
        superseded: false,
        clipped: false,
      },
    ],
    next_cursor: null,
  };
}

/** The fields of the page's job that the view reads. */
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

function card(title: string): HTMLElement {
  return screen.getByRole('heading', { name: title }).closest('section')!;
}

beforeEach(() => {
  vi.mocked(getAgentThreadContext).mockResolvedValue(view());
  vi.mocked(getRequestComposition).mockResolvedValue(null);
  vi.mocked(getThreadContextTiming).mockResolvedValue(null);
  vi.mocked(getThreadContextDna).mockResolvedValue(null);
  vi.mocked(getThreadContextCommands).mockResolvedValue(commandsPage());
  vi.mocked(getAgentFileActivity).mockResolvedValue(filesPage());
  vi.mocked(getAgentFileOperations).mockResolvedValue(operationsPage());
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  window.localStorage.clear();
});

describe('Command executions and File activity in the one-flow layout', () => {
  it('keeps both compact cards below the events, one of each, and opens their items with the page callbacks', async () => {
    const { onOpenPoint, onOpenTurn } = show();
    fireEvent.click(await screen.findByRole('button', { name: /Diagnostics/ }));
    const events = await vi.waitFor(() => card('Context events'));
    const files = await vi.waitFor(() => card('File activity'));
    const commands = await vi.waitFor(() => card('Command executions'));
    expect(events.compareDocumentPosition(files)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(files.compareDocumentPosition(commands)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getAllByRole('heading', { name: 'Command executions' })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { name: 'File activity' })).toHaveLength(1);

    // The card's heading renders before its executions have loaded.
    const list = await within(commands).findByRole('list', { name: 'Command executions' });
    const first = (await within(list).findAllByRole('listitem'))[0];
    fireEvent.click(within(first).getByRole('button', { expanded: false }));
    const details = within(first).getByLabelText('Execution details');
    fireEvent.click(within(details).getByRole('button', { name: 'Open step' }));
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j1', turnNo: 1, eventId: 601 });
    fireEvent.click(within(details).getByRole('button', { name: 'Open run' }));
    expect(onOpenTurn).toHaveBeenLastCalledWith('j1', 1);

    fireEvent.click(await within(files).findByLabelText('Show operations on a.ts'));
    expect(await within(files).findByText(/of 1 recorded operations shown/)).toBeInTheDocument();
    fireEvent.click(within(files).getAllByRole('button', { name: 'Step' })[0]);
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, eventId: 10 });
    fireEvent.click(within(files).getAllByRole('button', { name: 'Run' })[0]);
    expect(onOpenTurn).toHaveBeenLastCalledWith('j2', 2);
  });

  it('re-reads both cards when the running turn settles', async () => {
    const running = view();
    running.latest = { ...running.latest!, turn_active: true };
    running.turns = running.turns.map((turn, index) =>
      index === running.turns.length - 1 ? { ...turn, state: 'running' } : turn,
    );
    vi.mocked(getAgentThreadContext).mockResolvedValue(running);

    const runningJob: ContextJob = { ...JOB, state: 'running', conversationState: 'running' };
    const settledJob: ContextJob = { ...JOB, state: 'done', conversationState: 'idle' };
    const { rerender } = render(
      <LocaleProvider>
        <Page job={runningJob} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: /Diagnostics/ }));
    await screen.findByText('File activity');
    await screen.findByRole('heading', { name: 'Command executions' });
    const commandsBefore = vi.mocked(getThreadContextCommands).mock.calls.length;
    const filesBefore = vi.mocked(getAgentFileActivity).mock.calls.length;

    vi.mocked(getAgentThreadContext).mockResolvedValue(view());
    rerender(
      <LocaleProvider>
        <Page job={settledJob} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </LocaleProvider>,
    );
    await waitFor(() =>
      expect(vi.mocked(getThreadContextCommands).mock.calls.length).toBeGreaterThan(commandsBefore),
    );
    await waitFor(() =>
      expect(vi.mocked(getAgentFileActivity).mock.calls.length).toBeGreaterThan(filesBefore),
    );
  });
});
