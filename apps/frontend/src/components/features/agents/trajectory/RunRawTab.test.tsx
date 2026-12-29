// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readAttemptRecords, type AttemptRecords } from '@/lib/api/agents';
import { saveFile } from '@/lib/saveFile';
import type { AttemptLog, TrajectoryRecord } from '@/lib/api/agents/spans';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { attemptLog, call, text } from '@/test/trajectories';
import { RunRawTab } from './RunRawTab';

vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));
vi.mock('@/lib/api/agents', () => ({ readAttemptRecords: vi.fn() }));

const Raw = ({
  attempts,
  loading = false,
  failed = false,
}: Partial<Parameters<typeof RunRawTab>[0]>) => (
  <RunRawTab turnNo={3} attempts={attempts ?? []} {...{ loading, failed }} />
);

/** Two attempts at turn 3, of which the first was cut off. */
const ATTEMPTS: AttemptLog[] = [
  attemptLog([text('Building it.')], { attempt_id: 70, attempt_no: 1, turn_no: 3 }),
  attemptLog([text('Again.'), call('Bash', { command: 'make' }, 'made')], {
    attempt_id: 90,
    attempt_no: 2,
    turn_no: 3,
  }),
];

const stored = (attempt_id: number, seq: number) =>
  ({ attempt_id, seq, record: 'open', kind: 'text', no: seq }) as TrajectoryRecord;

const download = () => screen.getByRole('button', { name: 'Download' });
const section = (title: string) =>
  screen.getByRole('heading', { name: title }).closest('section') as HTMLElement;

beforeEach(() => {
  vi.mocked(saveFile).mockReset();
  vi.mocked(readAttemptRecords).mockReset();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('the list of a run’s records', () => {
  it('names each by its number, kind and name, under the attempt it is of', () => {
    render(<Raw attempts={ATTEMPTS} />);

    expect(screen.getByText('3 entries for Run 3, grouped by attempt.')).toBeInTheDocument();
    expect(
      within(section('Attempt 1 · 1 entry')).getByRole('button', { name: '#1 · text' }),
    ).toHaveAttribute('aria-expanded', 'false');
    const second = within(section('Attempt 2 · 2 entries'));
    expect(second.getByRole('button', { name: '#1 · text' })).toBeInTheDocument();

    fireEvent.click(second.getByRole('button', { name: '#2 · tool · Bash' }));
    const shown = second.getByRole('group', { name: '#2 · tool · Bash' });
    expect(JSON.parse(shown.textContent!)).toEqual(ATTEMPTS[1].spans[1]);
    expect(readAttemptRecords).not.toHaveBeenCalled();
  });

  it('writes out only the record that arrived, not the turn again', () => {
    const spans = Array.from({ length: 41 }, (_, index) => text(`record ${index + 1}`));
    const whole = attemptLog(spans);
    const page = render(<Raw attempts={[{ ...whole, spans: whole.spans.slice(0, 40) }]} />);
    const written = vi.spyOn(JSON, 'stringify');
    page.rerender(<Raw attempts={[whole]} />);
    expect(screen.getByText('#41 · text')).toBeInTheDocument();
    expect(written.mock.calls.map(([value]) => value)).toEqual([whole.spans[40]]);
  });

  it('says that there are none only once all of the turn has been read', () => {
    const page = render(<Raw loading />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');
    expect(screen.queryByText('This run stored no records.')).toBeNull();

    page.rerender(<Raw failed />);
    expect(screen.getByText(/records could not all be read/)).toBeInTheDocument();
    expect(screen.queryByText('This run stored no records.')).toBeNull();

    page.rerender(<Raw />);
    expect(screen.getByText('This run stored no records.')).toBeInTheDocument();
    expect(download()).toBeDisabled();
  });
});

describe('the download of a run', () => {
  it('saves every record the server has of each attempt, and says so', async () => {
    const started = vi.spyOn(toast, 'success').mockReturnValue('');
    vi.mocked(readAttemptRecords).mockImplementation(async (_job, attempt) => ({
      records: [stored(attempt, 1), stored(attempt, 2)],
      whole: true,
    }));
    render(<Raw attempts={ATTEMPTS} />);
    await act(async () => fireEvent.click(download()));

    expect(vi.mocked(readAttemptRecords).mock.calls.map(([job, id]) => [job, id])).toEqual([
      ['ajob_1', 70],
      ['ajob_1', 90],
    ]);
    const [file, name] = vi.mocked(saveFile).mock.lastCall!;
    expect(name).toBe('run-3-log.ndjson');
    expect((await file.text()).split('\n').map((line) => JSON.parse(line))).toEqual([
      { turn_no: 3, attempt_no: 1, ...stored(70, 1) },
      { turn_no: 3, attempt_no: 1, ...stored(70, 2) },
      { turn_no: 3, attempt_no: 2, ...stored(90, 1) },
      { turn_no: 3, attempt_no: 2, ...stored(90, 2) },
    ]);
    expect(started).toHaveBeenCalledWith('Download started: run-3-log.ndjson');
  });

  it('is held while it runs, without losing the focus, and says why it failed', async () => {
    const records = deferred<AttemptRecords>();
    vi.mocked(readAttemptRecords).mockReturnValueOnce(records.promise);
    render(<Raw attempts={ATTEMPTS} />);
    const button = download();
    button.focus();
    fireEvent.click(button);
    expect(button).toHaveTextContent('Downloading…');
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toHaveFocus();
    fireEvent.click(button);
    expect(readAttemptRecords).toHaveBeenCalledTimes(1);

    await act(async () =>
      records.reject(new APIError('INTERNAL_ERROR', 'The server is down', 500)),
    );
    expect(screen.getByRole('alert')).toHaveTextContent('The server is down');
    expect(saveFile).not.toHaveBeenCalled();
    expect(download()).not.toHaveAttribute('aria-disabled');
    expect(button).toHaveFocus();
  });
});
