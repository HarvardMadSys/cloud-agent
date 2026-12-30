// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ThreadCommandsApi } from '@/lib/api/agents';
import {
  getThreadContextCommands,
  readAttemptRecords,
  type AttemptRecords,
} from '@/lib/api/agents';
import { loadDictionary } from '@/lib/i18n/translate';
import type { TrajectoryRecord } from '@/lib/api/agents/spans';
import { command, commandsPage } from '@/test/contextCalls';
import { deferred } from '@/test/deferred';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { CommandExecutions } from './CommandExecutions';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getThreadContextCommands: vi.fn(),
  readAttemptRecords: vi.fn(),
}));

const mocked = vi.mocked(getThreadContextCommands);
const mockedRecords = vi.mocked(readAttemptRecords);

const ROWS = [
  command({ span_id: '1:1' }),
  command({
    span_id: '1:2',
    command: 'make build',
    program: 'make',
    status: 'failed',
    exit_code: 2,
    duration_ms: null,
  }),
  command({
    span_id: '1:3',
    command: 'npm run dev',
    program: 'npm',
    status: 'running',
    exit_code: null,
    background: true,
    duration_ms: 12_500,
    duration_measured: false,
  }),
];
const PAGE = commandsPage(ROWS, {
  counts: { all: 3, failed: 1, slow: 1, background: 1 },
  attention: {
    slowest: { command: 'npm run dev', duration_ms: 12_500 },
    failing: { name: 'make', count: 1 },
    repeats: { command: 'pytest -q', count: 2 },
    background: 1,
  },
  programs: [
    { name: 'pytest', count: 2, share: 2 / 3 },
    { name: 'make', count: 1, share: 1 / 3 },
  ],
});

function renderSection(props: Partial<Parameters<typeof CommandExecutions>[0]> = {}) {
  return render(
    <LocaleProvider>
      <CommandExecutions
        jobId="j1"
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
  mockedRecords.mockReset();
});

afterEach(cleanup);

describe('CommandExecutions', () => {
  it('shows the cumulative summary, the programs and a row per execution', async () => {
    mocked.mockResolvedValue(PAGE);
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
    mocked.mockResolvedValue(PAGE);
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
    expect(onOpenPoint).toHaveBeenCalledWith({ jobId: 'j1', turnNo: 1, spanId: '1:1' });
    fireEvent.click(within(details).getByRole('button', { name: 'Open run' }));
    expect(onOpenTurn).toHaveBeenCalledWith('j1', 1);
  });

  it('filters by state through the server and keeps the chip counts', async () => {
    mocked.mockResolvedValue(PAGE);
    renderSection();
    const filters = await screen.findByRole('group', { name: 'Show one kind of execution' });
    // The chips render before the first page; only their counts wait for it.
    expect(await within(filters).findByRole('button', { name: /^All\s*3$/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    mocked.mockResolvedValue(commandsPage([ROWS[1]], { counts: PAGE.counts }));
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
    mocked.mockResolvedValue(PAGE);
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
    mocked.mockResolvedValue(PAGE);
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
    mocked.mockResolvedValue(PAGE);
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
      commandsPage(ROWS.slice(0, 2), { page: { total: 3, next_cursor: 'next' } }),
    );
    renderSection();
    const more = await screen.findByRole('button', { name: 'Show more' });
    mocked.mockResolvedValue(commandsPage([ROWS[1], ROWS[2]]));
    fireEvent.click(more);
    const list = await screen.findByRole('list', { name: 'Command executions' });
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(3));
  });

  it('says that the next page could not be read, and reads it again on Retry', async () => {
    mocked.mockResolvedValueOnce(commandsPage(ROWS, { page: { total: 4, next_cursor: 'next' } }));
    mocked.mockRejectedValueOnce(new Error('offline'));
    mocked.mockResolvedValue(commandsPage([command({ span_id: '1:4' })]));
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
      commandsPage(ROWS, {
        coverage: {
          executions_total: 900,
          executions_covered: 500,
          truncated: true,
          copied_jobs_excluded: 2,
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
  });

  it('is empty, and says so, when the conversation has no commands', async () => {
    mocked.mockResolvedValue(commandsPage([]));
    renderSection();
    expect(
      await screen.findByText('No commands are recorded for this task yet.'),
    ).toBeInTheDocument();
  });

  /** The details of a command whose output is longer than its preview. */
  async function longResult(): Promise<HTMLElement> {
    const long = command({
      span_id: '7:3',
      job_id: 'j2',
      output_preview: 'beg',
      output_chars: 25,
      output_truncated: true,
    });
    mocked.mockResolvedValue(commandsPage([long]));
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
    fireEvent.click(within(item).getByRole('button', { expanded: false }));
    return within(item).getByLabelText('Execution details');
  }
  const loadFull = (details: HTMLElement) =>
    fireEvent.click(within(details).getByRole('button', { name: 'Load the full result' }));
  const opened: TrajectoryRecord = {
    record: 'open',
    seq: 5,
    attempt_id: 7,
    no: 3,
    kind: 'tool',
    name: 'Bash',
  };

  it('loads a longer result only when asked, and renders it as text', async () => {
    const details = await longResult();
    expect(within(details).getByText('The stored text is clipped.')).toBeInTheDocument();
    expect(mockedRecords).not.toHaveBeenCalled();
    const output = '<script>alert(1)</script>';
    mockedRecords.mockResolvedValue({
      records: [
        opened,
        { record: 'grow', seq: 6, attempt_id: 7, no: 3, text: 'as it ran' },
        { record: 'end', seq: 7, attempt_id: 7, no: 3, state: 'done', output },
      ],
      whole: true,
    });
    loadFull(details);
    expect(await within(details).findByText(output)).toBeInTheDocument();
    expect(details.querySelector('script')).toBeNull();
    expect(mockedRecords).toHaveBeenCalledWith('j2', 7, { spans: [3] });
    expect(within(details).queryByText('The stored text is clipped.')).toBeNull();
    expect(within(details).queryByRole('button', { name: /Load/ })).toBeNull();
  });

  it('says that a result was stored cut, also after all of it is loaded', async () => {
    const details = await longResult();
    const facts = { output_truncated: true };
    mockedRecords.mockResolvedValue({
      records: [
        opened,
        { record: 'end', seq: 7, attempt_id: 7, no: 3, state: 'done', output: 'all', facts },
      ],
      whole: true,
    });
    loadFull(details);
    expect(await within(details).findByText('all')).toBeInTheDocument();
    expect(within(details).getByText('The stored text is clipped.')).toBeInTheDocument();
    expect(within(details).queryByRole('button', { name: /Load/ })).toBeNull();
  });

  it('adds up what a command has printed so far', async () => {
    const details = await longResult();
    mockedRecords.mockResolvedValue({
      records: [
        opened,
        { record: 'grow', seq: 6, attempt_id: 7, no: 3, text: 'one ' },
        { record: 'grow', seq: 8, attempt_id: 7, no: 3, text: 'two' },
      ],
      whole: true,
    });
    loadFull(details);
    expect(await within(details).findByText('one two')).toBeInTheDocument();
  });

  it.each([
    ['cannot be read', () => Promise.reject(new Error('offline'))],
    ['is gone', () => Promise.resolve({ records: [], whole: true })],
  ])('keeps the row when the longer result %s', async (_why, answer) => {
    const details = await longResult();
    mockedRecords.mockImplementation(answer);
    loadFull(details);
    expect(await within(details).findByRole('alert')).toHaveTextContent(
      'The full result could not be loaded.',
    );
    expect(within(details).getByText('beg')).toBeInTheDocument();
  });

  it.each([
    ['stopped', 'Stopped'],
    ['left_running', 'Left running'],
    ['unknown', 'Unknown'],
  ] as const)('says that a command is %s, and does not call it failed', async (status, words) => {
    mocked.mockResolvedValue(commandsPage([command({ status, exit_code: null })]));
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    expect(within(list).getByText(words)).toBeInTheDocument();
    expect(within(list).queryByText(/✕|!/)).toBeNull();
  });

  it('shows nothing that claims a missing exit code is zero', async () => {
    mocked.mockResolvedValue(
      commandsPage([command({ exit_code: null, status: 'unknown', duration_ms: null })]),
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
    return PAGE;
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
        <CommandExecutions jobId="j1" active onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </LocaleProvider>,
    );
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(5_100);
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
    expect(signal?.aborted).toBe(false);
    resolveSecond!(commandsPage([command({ status: 'completed', output_preview: 'finished' })]));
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
    commandsPage([command({ span_id: `1:${id}`, command: `run ${id}` })], {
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
    onOpenPoint: vi.fn(),
    onOpenTurn: vi.fn(),
  };
  mocked.mockResolvedValue(PAGE);
  const { rerender } = render(
    <LocaleProvider>
      <CommandExecutions {...props} active />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
  mocked.mockResolvedValue(commandsPage([command({ status: 'completed' })]));
  rerender(
    <LocaleProvider>
      <CommandExecutions {...props} active={false} />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked.mock.calls.length).toBeGreaterThanOrEqual(2));
});

it('drops the longer result of a command that went on', async () => {
  const printing = { status: 'running', output_truncated: true } as const;
  mocked.mockResolvedValueOnce(commandsPage([command({ ...printing, output_preview: 'old' })]));
  const records = deferred<AttemptRecords>();
  mockedRecords.mockReturnValue(records.promise);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    renderSection({ active: true });
    const list = await screen.findByRole('list', { name: 'Command executions' });
    fireEvent.click(within(list).getAllByRole('button', { expanded: false })[0]);
    fireEvent.click(within(list).getByRole('button', { name: 'Load the full result' }));

    // A refresh finds that the command is over while the longer result is still being read.
    mocked.mockResolvedValue(commandsPage([command({ output_preview: 'new' })]));
    await vi.advanceTimersByTimeAsync(5_100);
    expect(await screen.findByText('new')).toBeInTheDocument();
    const stale = { record: 'end', seq: 2, attempt_id: 1, no: 1, output: 'stale' } as const;
    await act(async () => records.resolve({ records: [stale], whole: true }));
    expect(screen.queryByText('stale')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it('shows an unknown cumulative duration when nothing was measured', async () => {
  mocked.mockResolvedValue(commandsPage([command({ duration_ms: null })]));
  renderSection();
  const section = await loadedSection();
  const facts = within(section).getAllByText('no timing recorded');
  expect(facts.length).toBeGreaterThan(0);
  expect(within(section).queryByText('0ms')).toBeNull();
});

it('runs the queued final refresh after a settlement that lands mid-read', async () => {
  let resolveSecond: ((value: ThreadCommandsApi) => void) | undefined;
  mocked.mockResolvedValueOnce(commandsPage([command({ status: 'running' })]));
  mocked.mockImplementationOnce(
    () =>
      new Promise<ThreadCommandsApi>((resolve) => {
        resolveSecond = resolve;
      }),
  );
  mocked.mockResolvedValue(commandsPage([command({ status: 'completed' })]));
  const props = {
    jobId: 'j1',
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
    resolveSecond!(commandsPage([command({ status: 'running' })]));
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
  mocked.mockResolvedValue(commandsPage([command({ status: 'running' })]));
  const props = {
    jobId: 'j1',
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
  mocked.mockResolvedValue(commandsPage([command({ status: 'completed' })]));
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
  mocked.mockResolvedValue(PAGE);
  const { rerender } = render(
    <LocaleProvider>
      <CommandExecutions jobId="j1" active={false} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1));
  mocked.mockImplementationOnce(() => new Promise<ThreadCommandsApi>(() => {}));
  rerender(
    <LocaleProvider>
      <CommandExecutions jobId="j2" active={false} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
    </LocaleProvider>,
  );
  await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2));
  // The older read finishes late; it must not mark the new one idle.
  resolveOld!(PAGE);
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
        <CommandExecutions jobId="j1" active={false} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </LocaleProvider>,
    );
  }

  async function switchToChinese() {
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
  }

  it('changes language in place, without reading the commands again', async () => {
    mocked.mockResolvedValue(PAGE);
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
    mocked.mockResolvedValue(PAGE);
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
