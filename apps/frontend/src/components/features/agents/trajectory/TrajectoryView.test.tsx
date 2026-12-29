// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readAttemptRecords, readTrajectory } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import type { TrajectoryRecord } from '@/lib/api/agents/spans';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { deferred } from '@/test/deferred';
import { answer, attemptLog, call, happened, ownerMessage, text } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';

vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));
vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<object>()),
  readTrajectory: vi.fn(),
  readAttemptRecords: vi.fn(),
}));

// These tests read the full card; `TrajectoryOverviewCard.test.tsx` covers the strip.
beforeEach(() => {
  localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  localStorage.clear();
});

const JOBS = [
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state: 'succeeded',
    task_prompt: 'Fix the build',
    current_attempt_id: 1,
  }),
];

/** A build of 15 seconds and the answer. */
const BUILT = attemptLog([
  call('Bash', { command: 'cargo build' }, 'Compiling hybridinference', {
    started_at: '2026-08-19T10:00:00.000Z',
    duration_ms: 15_000,
  }),
  text('the build passes', { started_at: '2026-08-19T10:00:15.000Z', duration_ms: 0 }),
]);
const search = (value: string) =>
  fireEvent.change(screen.getByLabelText('Search steps'), { target: { value } });

describe('TrajectoryView', () => {
  it('reads as user, assistant tool request, tool input and output with a recorded hierarchy', () => {
    const attempt = attemptLog([
      ...answer(1, [
        call('commandExecution', 'cat README.md', 'Cloud Agent control plane'),
        text(''),
      ]),
      text('The repository runs coding agents.'),
    ]);
    render(<Harness attempts={[attempt]} jobs={JOBS} />);
    expect(screen.getByText('Fix the build')).toBeInTheDocument();
    const request = screen.getByRole('button', { name: 'assistantCalled a tool' });
    const tool = screen.getByText('Shell').closest('button')!;
    expect(within(tool).getByText('cat README.md')).toBeInTheDocument();
    expect(within(tool).getByText('→')).toBeInTheDocument();
    expect(within(tool).getByText('Cloud Agent control plane')).toBeInTheDocument();
    expect(tool).toHaveAttribute('data-parent-key', request.dataset.stepKey);
    expect(tool).toHaveClass('pl-3');
    expect(request.querySelector('[data-role-slot]')).toHaveClass('w-[68px]');
    expect(tool.querySelector('[data-role-slot]')).toHaveClass('w-[68px]');
    expect(screen.queryByText('Assistant message')).not.toBeInTheDocument();
    expect(screen.getByTestId('trajectory-overview-toolbar')).toHaveClass('sticky', 'top-0');
    search('control plane');
    expect(screen.getByText('Shell')).toBeInTheDocument();
    expect(screen.getByText('1 of 4')).toBeInTheDocument();
  });

  it('lists a message sent into the turn as the user, marked with the step it arrived during', () => {
    const steered = attemptLog([
      call('Bash', 'make', 'built'),
      ownerMessage('Also run the linter'),
      text('The build and the linter pass.'),
    ]);
    render(<Harness attempts={[steered]} jobs={JOBS} />);

    expect(screen.getByText('4 steps')).toBeInTheDocument();
    const row = screen.getByText('Also run the linter').closest('button')!;
    expect(within(row).getByText('user')).toBeInTheDocument();
    expect(within(row).getByText('Steer · during step 2')).toHaveAttribute(
      'title',
      'Sent while the turn ran. It arrived during step 2 of the turn’s trajectory.',
    );
    expect(screen.queryByText('runtime')).not.toBeInTheDocument();
    const prompt = screen.getByText('Fix the build').closest('button')!;
    expect(prompt.querySelector('[data-steer-badge]')).toBeNull();

    search('steer');
    expect(screen.getByText('1 of 4')).toBeInTheDocument();
  });

  it('keeps a runtime-only attempt out of the steps', () => {
    render(<Harness attempts={[attemptLog([happened('usage', { input_tokens: 3 })])]} />);
    expect(screen.getByText('0 steps')).toBeInTheDocument();
    expect(screen.getByText(/No execution steps recorded yet/)).toBeInTheDocument();
    expect(screen.queryByText(/input_tokens/)).not.toBeInTheDocument();
  });

  it('selects a step without opening an inline panel', () => {
    const onSelect = vi.fn();
    render(<Harness attempts={[BUILT]} onSelectStep={onSelect} />);

    fireEvent.click(screen.getByText('Bash'));

    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Payload')).toBeNull();
    expect(screen.getByText('Bash').closest('button')).toHaveAttribute('aria-current', 'true');
  });

  it('filters to the steps a query matches, and says so', () => {
    render(<Harness attempts={[BUILT]} />);

    search('cargo');

    expect(screen.getByText('1 of 2')).toBeInTheDocument();
    expect(screen.getByText('the build passes').closest('[data-step-key]')).toHaveTextContent(
      'Context, not a match:',
    );
  });

  it('selects a step when its minimap mark is clicked', () => {
    render(<Harness attempts={[BUILT]} />);

    const mark = screen.getByRole('button', { name: 'Bash (tool, step 1)' });
    expect(mark).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(mark);

    expect(mark).toHaveAttribute('aria-pressed', 'true');
    expect(
      screen.getByRole('button', { name: 'Assistant message (assistant, step 2)' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('shows the measured call duration on the row without inventing one', () => {
    render(<Harness attempts={[BUILT]} />);

    const row = screen.getByText('Bash').closest('button') as HTMLElement;
    expect(within(row).getByText('15s')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bash (tool, step 1)' }).getAttribute('title')).toBe(
      'Bash (tool) · 15s',
    );
  });

  it('offers Run details for each turn, reports which turn it belongs to, and marks where it starts', () => {
    const onOpenRun = vi.fn();
    const attempts = [
      attemptLog([text('first turn')], { job_id: 'ajob_0' }),
      attemptLog([text('second turn')], { attempt_id: 2, turn_no: 2 }),
    ];
    const { container } = render(<Harness attempts={attempts} onOpenRun={onOpenRun} />);

    const buttons = screen.getAllByRole('button', { name: 'Run details ›' });
    expect(buttons).toHaveLength(2);
    expect(container.querySelectorAll('[data-turn-boundary]')).toHaveLength(2);

    fireEvent.click(buttons[0]);

    expect(onOpenRun).toHaveBeenCalledWith('ajob_0', 1);
  });

  it('explains an empty trajectory rather than rendering a bare panel', () => {
    render(<Harness attempts={[]} />);

    expect(screen.getByText('This task stored no records.')).toBeInTheDocument();
  });

  it('says that an empty trajectory lacks what could not be read', () => {
    render(<Harness attempts={[]} incomplete />);

    expect(screen.getByText(/records could not all be read/)).toBeInTheDocument();
    expect(screen.queryByText('This task stored no records.')).toBeNull();
  });

  it('shows an event it has no words for by its name and what it holds', () => {
    render(
      <Harness
        attempts={[attemptLog([happened('something_new', { x: 1 }, { state: 'failed' })])]}
      />,
    );

    const row = screen.getByText('something_new').closest('button') as HTMLElement;
    expect(within(row).getByText('x: 1')).toBeInTheDocument();
  });

  it('scrolls to a new selection without dragging a reader back as steps arrive', () => {
    const shown = (selectedKey: string, attempt = BUILT) => (
      <Harness attempts={[attempt]} selectedKey={selectedKey} />
    );
    const view = render(shown('1:1'));
    const selected = screen.getByText('Bash').closest('button') as HTMLElement;
    const moved = screen.getByText('the build passes').closest('button') as HTMLElement;
    selected.scrollIntoView = vi.fn();
    moved.scrollIntoView = vi.fn();

    view.rerender(shown('1:2'));
    expect(moved.scrollIntoView).toHaveBeenCalledTimes(1);

    const { spans } = attemptLog([...BUILT.spans, text('and still passing')]);
    view.rerender(shown('1:2', { ...BUILT, spans }));
    expect(screen.getByText('and still passing')).toBeInTheDocument();
    expect(moved.scrollIntoView).toHaveBeenCalledTimes(1);
    expect(selected.scrollIntoView).not.toHaveBeenCalled();
  });
});

describe('the download of the log', () => {
  const button = () => screen.getByRole('button', { name: /^Download/ });
  const stored = (attempt_id: number, seq: number) =>
    ({ attempt_id, seq, record: 'open', kind: 'text', no: seq }) as TrajectoryRecord;
  /** The conversation as the server has it, which is more than the page has. */
  const CONVERSATION = [
    attemptLog([], { attempt_id: 9, attempt_no: 2, turn_no: 2, job_id: 'ajob_2' }),
    attemptLog([], { attempt_id: 4 }),
  ];

  it('saves every record of the conversation, oldest first, and is held while it reads them', async () => {
    const read = deferred<typeof CONVERSATION>();
    vi.mocked(readTrajectory).mockReturnValue(read.promise);
    vi.mocked(readAttemptRecords).mockImplementation(async (_job, attempt) => ({
      records: [stored(attempt, 1), stored(attempt, 2)],
      whole: true,
    }));
    const started = vi.spyOn(toast, 'success').mockReturnValue('');
    render(<Harness attempts={[BUILT]} />);
    expect(button()).toHaveAttribute(
      'title',
      'Save every stored record of this task as an .ndjson file',
    );
    expect(button().querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    button().focus();
    fireEvent.click(button());

    expect(button()).toHaveAttribute('aria-disabled', 'true');
    expect(button()).toHaveFocus();
    fireEvent.click(button());
    expect(readTrajectory).toHaveBeenCalledOnce();
    expect(vi.mocked(readTrajectory).mock.calls[0][0]).toBe('ajob_1');
    expect(saveFile).not.toHaveBeenCalled();

    await act(async () => read.resolve([...CONVERSATION]));
    await waitFor(() => expect(saveFile).toHaveBeenCalledOnce());
    const [file, name] = vi.mocked(saveFile).mock.calls[0];
    expect(name).toBe('task-log.ndjson');
    const lines = (await file.text()).split('\n').map((line) => JSON.parse(line));
    expect(lines).toEqual([
      { turn_no: 1, attempt_no: 1, ...stored(4, 1) },
      { turn_no: 1, attempt_no: 1, ...stored(4, 2) },
      { turn_no: 2, attempt_no: 2, ...stored(9, 1) },
      { turn_no: 2, attempt_no: 2, ...stored(9, 2) },
    ]);
    expect(started).toHaveBeenCalledWith('Download started: task-log.ndjson');
    expect(button()).not.toHaveAttribute('aria-disabled');
  });

  it('says that it failed each time, and can be tried again', async () => {
    vi.mocked(readTrajectory).mockRejectedValue(new APIError('INTERNAL', 'No database.', 500));
    const failed = vi.spyOn(toast, 'error').mockReturnValue('');
    render(<Harness attempts={[BUILT]} />);
    for (const times of [1, 2]) {
      await act(async () => fireEvent.click(button()));
      expect(failed).toHaveBeenCalledTimes(times);
      expect(button()).not.toHaveAttribute('aria-disabled');
    }
    expect(failed.mock.calls[0][0]).toBe('No database.');
    expect(saveFile).not.toHaveBeenCalled();
  });
});
