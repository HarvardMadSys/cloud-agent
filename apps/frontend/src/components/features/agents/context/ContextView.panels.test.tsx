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
  type ThreadContextApi,
} from '@/lib/api/agents';
import {
  command,
  commandsPage,
  fileOperation,
  fileRow,
  filesPage,
  operationsPage,
} from '@/test/contextCalls';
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

const COMMANDS = commandsPage([
  command({ span_id: '1:4' }),
  command({ span_id: '2:7', job_id: 'j2', turn_no: 2, command: 'make build', status: 'failed' }),
]);
const FILES = filesPage([fileRow({ path: '/workspace/a.ts' })]);
const OPERATIONS = operationsPage([fileOperation({ span_id: '2:9', path: '/workspace/a.ts' })]);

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
  vi.mocked(getThreadContextCommands).mockResolvedValue(COMMANDS);
  vi.mocked(getAgentFileActivity).mockResolvedValue(FILES);
  vi.mocked(getAgentFileOperations).mockResolvedValue(OPERATIONS);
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
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j1', turnNo: 1, spanId: '1:4' });
    fireEvent.click(within(details).getByRole('button', { name: 'Open run' }));
    expect(onOpenTurn).toHaveBeenLastCalledWith('j1', 1);

    fireEvent.click(await within(files).findByLabelText('Show operations on a.ts'));
    expect(await within(files).findByText(/of 1 recorded operations shown/)).toBeInTheDocument();
    fireEvent.click(within(files).getAllByRole('button', { name: 'Step' })[0]);
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, spanId: '2:9' });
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
