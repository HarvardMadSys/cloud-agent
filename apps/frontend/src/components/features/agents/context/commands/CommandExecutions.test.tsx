// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { CommandExecutionApi, ThreadCommandsApi } from '@/lib/api/agents';
import { getEventContent, getThreadContextCommands } from '@/lib/api/agents';
import { loadDictionary } from '@/lib/i18n/translate';
import { deferred } from '@/test/deferred';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { CommandExecutions } from './CommandExecutions';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getThreadContextCommands: vi.fn(),
  getEventContent: vi.fn(),
}));

const mocked = vi.mocked(getThreadContextCommands);
const mockedContent = vi.mocked(getEventContent);

function execution(overrides: Partial<CommandExecutionApi> = {}): CommandExecutionApi {
  return {
    id: '1:c1',
    job_id: 'j1',
    turn_no: 1,
    attempt_id: 1,
    attempt_no: 1,
    command: 'pytest -q',
    command_truncated: false,
    cwd: '/work',
    status: 'completed',
    exit_code: 0,
    tool_error: false,
    background: false,
    superseded: false,
    duration_ms: 1_200,
    duration_basis: 'recorded',
    at: '2026-10-30T09:00:00Z',
    event_id: 1,
    result_event_id: 2,
    output_preview: 'ok',
    output_chars: 2,
    output_truncated: false,
    program: 'pytest',
    runtime: 'claude-code',
    tool: 'Bash',
    ...overrides,
  };
}

const ROWS: CommandExecutionApi[] = [
  execution({ id: '1:c1', event_id: 1 }),
  execution({
    id: '1:c2',
    event_id: 2,
    command: 'make build',
    program: 'make',
    status: 'failed',
    exit_code: 2,
    tool_error: true,
    duration_ms: null,
    duration_basis: null,
  }),
  execution({
    id: '1:c3',
    event_id: 3,
    command: 'npm run dev',
    program: 'npm',
    status: 'running',
    exit_code: null,
    background: true,
    duration_ms: 12_500,
    duration_basis: 'events',
  }),
];

function page(overrides: Partial<ThreadCommandsApi> = {}): ThreadCommandsApi {
  return {
    generated_at: '2026-10-30T09:00:00Z',
    slow_cutoff_ms: 10_000,
    summary: {
      total: 3,
      settled: 2,
      failed: 1,
      failure_rate: 0.5,
      cumulative_ms: 13_700,
      durations_known: 2,
      durations_missing: 1,
      running: 0,
      unknown: 0,
      duration_basis: 'recorded',
      background: 1,
    },
    coverage: {
      executions_total: 3,
      executions_covered: 3,
      truncated: false,
      copied_jobs_excluded: 0,
      unsupported_runtimes: [],
      results_partial: false,
    },
    counts: { all: 3, failed: 1, slow: 1, background: 1 },
    attention: {
      slowest: ROWS[2],
      failing: { name: 'make', count: 1, share: 1 },
      repeats: { command: 'pytest -q', count: 2 },
      background: 1,
    },
    programs: [
      { name: 'pytest', count: 2, share: 2 / 3 },
      { name: 'make', count: 1, share: 1 / 3 },
    ],
    executions: ROWS,
    page: { total: 3, next_cursor: null },
    program: null,
    ...overrides,
  };
}

function renderSection(props: Partial<Parameters<typeof CommandExecutions>[0]> = {}) {
  return render(
    <LocaleProvider>
      <CommandExecutions
        jobId="j1"
        conversationKey="t1"
        active={false}
        onOpenPoint={vi.fn()}
        onOpenTurn={vi.fn()}
        {...props}
      />
    </LocaleProvider>,
  );
}

/**
 * The section once its first page has loaded. Its heading and controls render
 * before the read resolves, so awaiting them alone races the data.
 */
async function loadedSection(): Promise<HTMLElement> {
  const list = await screen.findByRole('list', { name: 'Command executions' });
  return list.closest('section')!;
}

beforeEach(() => {
  localStorage.clear();
  mocked.mockReset();
  mockedContent.mockReset();
});

afterEach(cleanup);

describe('CommandExecutions', () => {
  it('shows the cumulative summary, the programs and a row per execution', async () => {
    mocked.mockResolvedValue(page());
    renderSection();

    const section = await loadedSection();
    expect(
      within(section).getByRole('heading', { name: 'Command executions' }),
    ).toBeInTheDocument();
    expect(within(section).getByText('settled executions')).toBeInTheDocument();
    expect(within(section).getByText('cumulative duration')).toBeInTheDocument();
    expect(within(section).getByText('1 · 50%')).toBeInTheDocument();
    expect(within(section).getByText('13.7s')).toBeInTheDocument();
    expect(within(section).getAllByText('—').length).toBeGreaterThan(0);
    // The failure rate's denominator is a tooltip on the Failed value, not a
    // paragraph, and running executions stay out of it.
    expect(within(section).getByTitle(/failed ÷ settled/)).toBeInTheDocument();
    expect(within(section).getByText(/Running/)).toBeInTheDocument();
    expect(within(section).getAllByText('12.5s').length).toBeGreaterThan(0);
    expect(within(section).getByTitle('Filter the list to pytest')).toBeInTheDocument();
    expect(within(section).getByText('67%')).toBeInTheDocument();
    const filters = screen.getByRole('group', { name: 'Show one kind of execution' });
    expect(await within(filters).findByRole('button', { name: /^Slow\s*1$/ })).toHaveAttribute(
      'title',
      'A command at or over 10s is slow.',
    );
    const list = within(section).getByRole('list', { name: 'Command executions' });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(within(items[0]).getByText('R1 · A1')).toBeInTheDocument();
    expect(within(items[0]).getByText('R1 · A1').closest('[title]')).toHaveAttribute(
      'title',
      'Run 1, attempt 1 (a retry is another attempt).',
    );
  });

  it('expands a row to its command, cwd, result and navigation', async () => {
    mocked.mockResolvedValue(page());
    const onOpenPoint = vi.fn();
    const onOpenTurn = vi.fn();
    renderSection({ onOpenPoint, onOpenTurn });
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const first = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(first).getByRole('button', { expanded: false }));

    const details = within(first).getByLabelText('Execution details');
    expect(within(details).getByText('/work')).toBeInTheDocument();
    expect(within(details).getByText(/exit 0/)).toBeInTheDocument();
    expect(within(details).getByText('ok')).toBeInTheDocument();

    fireEvent.click(within(details).getByRole('button', { name: 'Open step' }));
    expect(onOpenPoint).toHaveBeenCalledWith({ jobId: 'j1', turnNo: 1, eventId: 1 });
    fireEvent.click(within(details).getByRole('button', { name: 'Open run' }));
    expect(onOpenTurn).toHaveBeenCalledWith('j1', 1);
  });

  it('filters by state through the server and keeps the chip counts', async () => {
    mocked.mockResolvedValue(page());
    renderSection();
    const filters = await screen.findByRole('group', { name: 'Show one kind of execution' });
    // The chips render before the first page; only their counts wait for it.
    expect(await within(filters).findByRole('button', { name: /^All\s*3$/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    mocked.mockResolvedValue(
      page({
        executions: [ROWS[1]],
        counts: { all: 3, failed: 1, slow: 1, background: 1 },
        page: { total: 1, next_cursor: null },
      }),
    );
    fireEvent.click(within(filters).getByRole('button', { name: /^Failed\s*1$/ }));
    await waitFor(() =>
      expect(mocked).toHaveBeenLastCalledWith(
        'j1',
        expect.objectContaining({ filter: 'failed' }),
        expect.anything(),
      ),
    );
  });

  it('sorts by slowest and by latest through the server', async () => {
    mocked.mockResolvedValue(page());
    renderSection();
    const sorts = await screen.findByRole('group', { name: 'Sort the list' });
    fireEvent.click(within(sorts).getByRole('button', { name: 'Slowest' }));
    await waitFor(() =>
      expect(mocked).toHaveBeenLastCalledWith(
        'j1',
        expect.objectContaining({ sort: 'slowest' }),
        expect.anything(),
      ),
    );
  });

  it('searches the command text through the server after typing', async () => {
    mocked.mockResolvedValue(page());
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderSection();
      const search = await screen.findByRole('searchbox', {
        name: 'Filter commands by text, working directory or program',
      });
      fireEvent.change(search, { target: { value: 'make' } });
      await vi.advanceTimersByTimeAsync(300);
      await waitFor(() =>
        expect(mocked).toHaveBeenLastCalledWith(
          'j1',
          expect.objectContaining({ q: 'make' }),
          expect.anything(),
        ),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('narrows by program when a histogram row is chosen', async () => {
    mocked.mockResolvedValue(page());
    renderSection();
    const program = await screen.findByTitle('Filter the list to pytest');
    fireEvent.click(program);
    await waitFor(() =>
      expect(mocked).toHaveBeenLastCalledWith(
        'j1',
        expect.objectContaining({ program: 'pytest' }),
        expect.anything(),
      ),
    );
  });

  it('appends the next page and never repeats a row', async () => {
    mocked.mockResolvedValue(
      page({
        page: { total: 3, next_cursor: 'next' },
        executions: ROWS.slice(0, 2),
      }),
    );
    renderSection();
    const more = await screen.findByRole('button', { name: 'Show more' });
    mocked.mockResolvedValue(
      page({
        page: { total: 3, next_cursor: null },
        executions: [ROWS[1], ROWS[2]],
      }),
    );
    fireEvent.click(more);
    const list = await screen.findByRole('list', { name: 'Command executions' });
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(3));
  });

  it('says that the next page could not be read, and reads it again on Retry', async () => {
    mocked.mockResolvedValueOnce(page({ page: { total: 3, next_cursor: 'next' } }));
    mocked.mockRejectedValueOnce(new Error('offline'));
    mocked.mockResolvedValue(page({ executions: [execution({ id: '1:c4' })] }));
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: 'Show more' }));
    const failed = 'The rest of the list could not be read.';
    expect(await screen.findByText(failed)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    const list = screen.getByRole('list', { name: 'Command executions' });
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(4));
    expect(mocked.mock.calls[2][1]).toMatchObject({ cursor: 'next' });
    expect(screen.queryByText(failed)).not.toBeInTheDocument();
  });

  it('says how much of the conversation this read covered', async () => {
    mocked.mockResolvedValue(
      page({
        coverage: {
          executions_total: 900,
          executions_covered: 500,
          truncated: true,
          copied_jobs_excluded: 2,
          unsupported_runtimes: ['goose'],
          results_partial: false,
        },
      }),
    );
    renderSection();
    const section = await loadedSection();
    expect(
      within(section).getByText('Covering the newest 500 of 900 recorded executions.'),
    ).toBeInTheDocument();
    expect(
      within(section).getByText('Runs copied from the original task are not counted: 2.'),
    ).toBeInTheDocument();
    expect(
      within(section).getByText(/command format is not recognized: goose/),
    ).toBeInTheDocument();
  });

  it('is empty, and says so, when the conversation has no commands', async () => {
    mocked.mockResolvedValue(
      page({
        summary: {
          ...page().summary,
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
        counts: { all: 0, failed: 0, slow: 0, background: 0 },
        attention: { slowest: null, failing: null, repeats: null, background: 0 },
        programs: [],
        executions: [],
        page: { total: 0, next_cursor: null },
      }),
    );
    renderSection();
    expect(
      await screen.findByText('No commands are recorded for this task yet.'),
    ).toBeInTheDocument();
  });

  it('loads a longer result only when asked, and renders it as text', async () => {
    const long = execution({
      output_preview: 'x'.repeat(3_000),
      output_chars: 9_000,
      output_truncated: true,
    });
    mocked.mockResolvedValue(page({ executions: [long], page: { total: 1, next_cursor: null } }));
    mockedContent.mockResolvedValue({
      event_id: 70,
      event_type: 'tool_result',
      phase: null,
      offset: 0,
      text: '<script>alert(1)</script>',
      total_chars: 25,
      truncated: false,
      next_offset: null,
    });
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(item).getByRole('button', { expanded: false }));
    const details = within(item).getByLabelText('Execution details');
    fireEvent.click(within(details).getByRole('button', { name: 'Load the full result' }));
    await waitFor(() =>
      expect(within(details).getByText('<script>alert(1)</script>')).toBeInTheDocument(),
    );
    expect(details.querySelector('script')).toBeNull();
  });

  it('shows a failure to load the longer result without losing the row', async () => {
    const long = execution({ output_preview: 'x', output_chars: 9_000, output_truncated: true });
    mocked.mockResolvedValue(page({ executions: [long], page: { total: 1, next_cursor: null } }));
    mockedContent.mockRejectedValue(new Error('offline'));
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(item).getByRole('button', { expanded: false }));
    const details = within(item).getByLabelText('Execution details');
    fireEvent.click(within(details).getByRole('button', { name: 'Load the full result' }));
    expect(await within(details).findByRole('alert')).toHaveTextContent(
      'The full result could not be loaded.',
    );
  });

  it('shows nothing that claims a missing exit code is zero', async () => {
    mocked.mockResolvedValue(
      page({
        executions: [execution({ exit_code: null, status: 'unknown', duration_ms: null })],
        page: { total: 1, next_cursor: null },
      }),
    );
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(item).getByRole('button', { expanded: false }));
    const details = within(item).getByLabelText('Execution details');
    expect(within(details).getByText(/no exit code recorded/)).toBeInTheDocument();
    expect(within(details).queryByText('exit 0')).toBeNull();
  });
});

it('refreshes a running turn with a request whose signal stays live, and renders the change', async () => {
  let signal: AbortSignal | undefined;
  let resolveSecond: ((value: ThreadCommandsApi) => void) | undefined;
  mocked.mockImplementationOnce(async (_job, _query, given) => {
    signal = given;
    return page();
  });
  mocked.mockImplementationOnce(
    (_job, _query, given) =>
      new Promise<ThreadCommandsApi>((resolve) => {
        signal = given;
        resolveSecond = resolve;
      }),
  );
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(
      <LocaleProvider>
        <CommandExecutions
          jobId="j1"
          conversationKey="t1"
          active
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
        />
      </LocaleProvider>,
    );
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(5_100);
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
    expect(signal?.aborted).toBe(false);
    resolveSecond!(
      page({
        executions: [execution({ id: '1:c1', status: 'completed', output_preview: 'finished' })],
      }),
    );
    const list = await screen.findByRole('list', { name: 'Command executions' });
    await waitFor(() =>
      expect(
        within(within(list).getAllByRole('listitem')[0]).getByText(/Completed/),
      ).toBeInTheDocument(),
    );
  } finally {
    vi.useRealTimers();
  }
});

describe('a refresh after Show more', () => {
  const rows = (id: number, next: string | null) =>
    page({
      executions: [execution({ id: `1:c${id}`, command: `run ${id}` })],
      page: { total: 2, next_cursor: next },
    });
  const commands = () => screen.getAllByText(/^run \d$/).map((row) => row.textContent);
  const more = () => screen.findByRole('button', { name: 'Show more' });
  const query = (call: number) => mocked.mock.calls[call][1];

  beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => void vi.useRealTimers());

  it('reads all the rows shown in one request, then waits from its answer', async () => {
    mocked.mockResolvedValueOnce(rows(1, 'old')).mockResolvedValueOnce(rows(2, null));
    const slow = deferred<ThreadCommandsApi>();
    mocked.mockReturnValueOnce(slow.promise).mockReturnValue(new Promise(() => {}));
    renderSection({ active: true });
    fireEvent.click(await more());
    await waitFor(() => expect(commands()).toEqual(['run 1', 'run 2']));

    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(mocked).toHaveBeenCalledTimes(3);
    expect(query(2)).toMatchObject({ cursor: null, limit: 100 });
    // Still out when the next one would have been due.
    await act(() => vi.advanceTimersByTimeAsync(7_000));
    expect(commands()).toEqual(['run 1', 'run 2']);
    await act(async () => slow.resolve(rows(3, null)));
    expect(commands()).toEqual(['run 3']);
    await act(() => vi.advanceTimersByTimeAsync(4_000));
    expect(mocked).toHaveBeenCalledTimes(3);
    await act(() => vi.advanceTimersByTimeAsync(1_100));
    expect(mocked).toHaveBeenCalledTimes(4);
  });

  it('keeps the focus on Show more while it reads, then on the first command it added', async () => {
    const answer = deferred<ThreadCommandsApi>();
    mocked.mockResolvedValueOnce(rows(1, 'next')).mockReturnValueOnce(answer.promise);
    renderSection();
    const button = await more();
    press(button);
    expectWaiting(button, mocked, 2);
    await act(async () => answer.resolve(rows(2, null)));
    expect(screen.getByText('run 2').closest('li')).toHaveFocus();
  });

  it('leaves Show more in use, which goes first', async () => {
    mocked.mockResolvedValueOnce(rows(1, 'next')).mockReturnValueOnce(new Promise(() => {}));
    const answer = deferred<ThreadCommandsApi>();
    mocked.mockReturnValueOnce(answer.promise).mockResolvedValue(rows(3, null));
    renderSection({ active: true });
    await more();
    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(mocked).toHaveBeenCalledTimes(2);

    expectReady(await more());
    fireEvent.click(await more());
    expect(mocked.mock.calls[1][2]?.aborted).toBe(true);
    expect(query(2)).toMatchObject({ cursor: 'next' });
    expect(await more()).toHaveAttribute('aria-disabled', 'true');
    // The refresh it stopped runs once the page is in, for both pages.
    await act(async () => answer.resolve(rows(2, null)));
    expect(query(3)).toMatchObject({ cursor: null, limit: 100 });
    expect(commands()).toEqual(['run 3']);
  });

  it('reads what one request cannot hold from its cursor', async () => {
    for (let id = 1; id < 5; id += 1) mocked.mockResolvedValueOnce(rows(id, `after ${id}`));
    mocked.mockResolvedValueOnce(rows(5, null));
    renderSection({ active: true });
    for (let shown = 1; shown < 5; shown += 1) {
      await waitFor(() => expect(commands()).toHaveLength(shown));
      fireEvent.click(await more());
    }
    await waitFor(() => expect(commands()).toHaveLength(5));

    const last = deferred<ThreadCommandsApi>();
    mocked.mockResolvedValueOnce(rows(6, 'after 200')).mockReturnValueOnce(last.promise);
    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(query(5)).toMatchObject({ cursor: null, limit: 200 });
    expect(query(6)).toMatchObject({ cursor: 'after 200', limit: 50 });
    expect(commands()).toHaveLength(5);
    await act(async () => last.resolve(rows(7, null)));
    expect(commands()).toEqual(['run 6', 'run 7']);
  });
});

it('reads once more when a turn stops running, so a settled command is not left Running', async () => {
  const props = {
    jobId: 'j1',
    conversationKey: 't1',
    onOpenPoint: vi.fn(),
    onOpenTurn: vi.fn(),
  };
  mocked.mockResolvedValue(page());
  const { rerender } = render(
    <LocaleProvider>
      <CommandExecutions {...props} active />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
  mocked.mockResolvedValue(page({ executions: [execution({ status: 'completed' })] }));
  rerender(
    <LocaleProvider>
      <CommandExecutions {...props} active={false} />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked.mock.calls.length).toBeGreaterThanOrEqual(2));
});

it('drops detail state when a refreshed result replaces the old one', async () => {
  const first = execution({
    result_event_id: 2,
    output_preview: 'old',
    output_chars: 3,
    output_truncated: true,
  });
  mocked.mockResolvedValueOnce(
    page({ executions: [first], page: { total: 1, next_cursor: null } }),
  );
  let resolveContent: ((value: Awaited<ReturnType<typeof getEventContent>>) => void) | undefined;
  mockedContent.mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveContent = resolve;
      }),
  );
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(
      <LocaleProvider>
        <CommandExecutions
          jobId="j1"
          conversationKey="t1"
          active
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
        />
      </LocaleProvider>,
    );
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(item).getByRole('button', { expanded: false }));
    const details = within(item).getByLabelText('Execution details');
    fireEvent.click(within(details).getByRole('button', { name: 'Load the full result' }));

    // A periodic refresh moves the same execution to a new result while the
    // old content fetch is still in flight.
    mocked.mockResolvedValue(
      page({
        executions: [execution({ result_event_id: 9, output_preview: 'new', output_chars: 3 })],
        page: { total: 1, next_cursor: null },
      }),
    );
    await vi.advanceTimersByTimeAsync(5_100);
    await waitFor(() => expect(screen.getByText('new')).toBeInTheDocument());
    resolveContent?.({
      event_id: 70,
      event_type: 'tool_result',
      phase: null,
      offset: 0,
      text: 'stale-old-text',
      total_chars: 3,
      truncated: false,
      next_offset: null,
    });
    await waitFor(() => expect(screen.queryByText('stale-old-text')).toBeNull());
  } finally {
    vi.useRealTimers();
  }
});

it('shows an unknown cumulative duration when nothing was measured', async () => {
  mocked.mockResolvedValue(
    page({
      summary: {
        ...page().summary,
        cumulative_ms: 0,
        durations_known: 0,
        durations_missing: 19,
      },
    }),
  );
  renderSection();
  const section = await loadedSection();
  const facts = within(section).getAllByText('no timing recorded');
  expect(facts.length).toBeGreaterThan(0);
  expect(within(section).queryByText('0ms')).toBeNull();
});

it('continues a long result by offset instead of hiding the rest', async () => {
  const long = execution({
    output_preview: 'x'.repeat(3_000),
    output_chars: 25_000,
    output_truncated: true,
  });
  mocked.mockResolvedValue(page({ executions: [long], page: { total: 1, next_cursor: null } }));
  mockedContent.mockImplementation(async (_job, _event, offset = 0) => {
    if (offset === 0) {
      return {
        event_id: 70,
        event_type: 'tool_result',
        phase: null,
        offset: 0,
        text: 'first-page',
        total_chars: 25_000,
        truncated: false,
        next_offset: 10,
      };
    }
    return {
      event_id: 70,
      event_type: 'tool_result',
      phase: null,
      offset: 10,
      text: '-second-page',
      total_chars: 25_000,
      truncated: false,
      next_offset: null,
    };
  });
  renderSection();
  const list = await screen.findByRole('list', { name: 'Command executions' });
  const item = within(list).getAllByRole('listitem')[0];
  fireEvent.click(within(item).getByRole('button', { expanded: false }));
  const details = within(item).getByLabelText('Execution details');
  fireEvent.click(within(details).getByRole('button', { name: 'Load the full result' }));
  expect(await within(details).findByText('first-page')).toBeInTheDocument();
  expect(mockedContent).toHaveBeenLastCalledWith('j1', 2, 0);
  fireEvent.click(within(details).getByRole('button', { name: 'Load more' }));
  await waitFor(() =>
    expect(within(details).getByText('first-page-second-page')).toBeInTheDocument(),
  );
  expect(mockedContent).toHaveBeenLastCalledWith('j1', 2, 10);
});

it('runs the queued final refresh after a settlement that lands mid-read', async () => {
  let resolveSecond: ((value: ThreadCommandsApi) => void) | undefined;
  mocked.mockResolvedValueOnce(page({ executions: [execution({ status: 'running' })] }));
  mocked.mockImplementationOnce(
    () =>
      new Promise<ThreadCommandsApi>((resolve) => {
        resolveSecond = resolve;
      }),
  );
  mocked.mockResolvedValue(page({ executions: [execution({ status: 'completed' })] }));
  const props = {
    jobId: 'j1',
    conversationKey: 't1',
    onOpenPoint: vi.fn(),
    onOpenTurn: vi.fn(),
  };
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { rerender } = render(
      <LocaleProvider>
        <CommandExecutions {...props} active />
      </LocaleProvider>,
    );
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(5_100);
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
    rerender(
      <LocaleProvider>
        <CommandExecutions {...props} active={false} />
      </LocaleProvider>,
    );
    // The in-flight refresh resolves as still running; the queued final read
    // must follow and render the settled state.
    resolveSecond!(page({ executions: [execution({ status: 'running' })] }));
    await waitFor(() => expect(mocked.mock.calls.length).toBeGreaterThanOrEqual(3));
    const list = await screen.findByRole('list', { name: 'Command executions' });
    await waitFor(() =>
      expect(
        within(within(list).getAllByRole('listitem')[0]).getByText(/Completed/),
      ).toBeInTheDocument(),
    );
  } finally {
    vi.useRealTimers();
  }
});

it('runs the queued final refresh when the tab becomes visible again', async () => {
  mocked.mockResolvedValue(page({ executions: [execution({ status: 'running' })] }));
  const props = {
    jobId: 'j1',
    conversationKey: 't1',
    onOpenPoint: vi.fn(),
    onOpenTurn: vi.fn(),
  };
  const { rerender } = render(
    <LocaleProvider>
      <CommandExecutions {...props} active />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
  const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  mocked.mockResolvedValue(page({ executions: [execution({ status: 'completed' })] }));
  rerender(
    <LocaleProvider>
      <CommandExecutions {...props} active={false} />
    </LocaleProvider>,
  );
  const before = mocked.mock.calls.length;
  hidden.mockReturnValue('visible');
  document.dispatchEvent(new Event('visibilitychange'));
  await waitFor(() => expect(mocked.mock.calls.length).toBeGreaterThan(before));
  hidden.mockRestore();
});

it("does not let an aborted older read clear the newer request's state", async () => {
  let resolveOld: ((value: ThreadCommandsApi) => void) | undefined;
  mocked.mockImplementationOnce(
    () =>
      new Promise<ThreadCommandsApi>((resolve) => {
        resolveOld = resolve;
      }),
  );
  mocked.mockResolvedValue(page());
  const { rerender } = render(
    <LocaleProvider>
      <CommandExecutions
        jobId="j1"
        conversationKey="t1"
        active={false}
        onOpenPoint={vi.fn()}
        onOpenTurn={vi.fn()}
      />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
  mocked.mockImplementationOnce(() => new Promise<ThreadCommandsApi>(() => {}));
  rerender(
    <LocaleProvider>
      <CommandExecutions
        jobId="j2"
        conversationKey="t2"
        active={false}
        onOpenPoint={vi.fn()}
        onOpenTurn={vi.fn()}
      />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
  // The older read finishes late; it must not mark the new one idle.
  resolveOld!(page());
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(mocked.mock.calls.length).toBe(2);
});

// A change of language re-renders the section from what it holds; it reads nothing and keeps an
// error on screen.
describe('CommandExecutions through a change of language', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  function renderSwitchable() {
    return render(
      <LocaleProvider>
        <LanguageMenu />
        <CommandExecutions
          jobId="j1"
          conversationKey="t1"
          active={false}
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
        />
      </LocaleProvider>,
    );
  }

  async function switchToChinese() {
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
  }

  it('changes language in place, without reading the commands again', async () => {
    mocked.mockResolvedValue(page());
    renderSwitchable();
    await loadedSection();

    await switchToChinese();

    expect(mocked).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('list', { name: '命令执行' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '命令执行' })).toBeInTheDocument();
    expect(screen.getByText('已结算执行')).toBeInTheDocument();
    expect(screen.getByText('合计耗时')).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });

  it('keeps a failed read on screen, and says its own words again in the new language', async () => {
    // Not an Error, so the section words the failure itself.
    mocked.mockRejectedValueOnce('offline');
    mocked.mockResolvedValue(page());
    renderSwitchable();
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Command executions could not be read.Retry',
    );

    await switchToChinese();

    expect(mocked).toHaveBeenCalledTimes(1);
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toBe('命令执行读取失败。重试');
    expect(within(alert).getByRole('button', { name: '重试' })).toBeVisible();
  });
});
