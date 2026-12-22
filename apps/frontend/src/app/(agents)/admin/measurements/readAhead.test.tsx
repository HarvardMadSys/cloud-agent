// @vitest-environment jsdom
// A later visit to Measurements reads the run that was the newest last time beside the list.
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Profiler } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => new Promise(() => {}),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/lib/api/adminMeasurements', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminMeasurements')>()),
  listProfilingRuns: vi.fn(),
  listMeasurements: vi.fn(),
  summarizeProfilingRun: vi.fn(),
  getMeasurementWriterStatus: () => new Promise(() => {}),
  getProfilingControl: () => new Promise(() => {}),
}));

import {
  listMeasurements,
  listProfilingRuns,
  summarizeProfilingRun,
} from '@/lib/api/adminMeasurements';
import { deferred } from '@/test/deferred';
import { group, page, row, run } from './measurementTestFixtures';
import AdminMeasurementsPage from './page';

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listProfilingRuns).mockResolvedValue({ runs: [run()] });
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockResolvedValue({ groups: [group()] });
});
afterEach(cleanup);

function samples(): HTMLElement {
  return screen.getByRole('heading', { name: 'Samples' }).closest('section')!;
}

function timings(): HTMLElement {
  return screen.getByRole('heading', { name: 'Timings' }).closest('section')!;
}

async function sampleButton(label: string): Promise<HTMLElement> {
  await screen.findByRole('heading', { name: 'Samples' });
  return within(samples()).findByRole('button', { name: label });
}

it('reads the run the list named last beside the list, and shows it once the list names it again', async () => {
  const first = render(<AdminMeasurementsPage />);
  await sampleButton('File listing');
  first.unmount();
  vi.mocked(listMeasurements).mockClear();
  vi.mocked(summarizeProfilingRun).mockClear();
  const list = deferred<Awaited<ReturnType<typeof listProfilingRuns>>>();
  vi.mocked(listProfilingRuns).mockReturnValue(list.promise);

  render(<AdminMeasurementsPage />);
  await act(async () => {});
  expect(vi.mocked(summarizeProfilingRun).mock.calls[0][0]).toBe('run-1');
  expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({ run_id: 'run-1' });
  // Both have answered, and the list may still name a newer run.
  expect(screen.queryByRole('heading', { name: 'Samples' })).not.toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();

  await act(async () => list.resolve({ runs: [run()] }));
  expect(within(samples()).getByRole('button', { name: 'File listing' })).toBeVisible();
  expect(within(timings()).getByRole('table')).toBeVisible();
  expect(listMeasurements).toHaveBeenCalledTimes(1);
  expect(summarizeProfilingRun).toHaveBeenCalledTimes(1);
});

it('shows nothing it read ahead when a newer run has started', async () => {
  const first = render(<AdminMeasurementsPage />);
  await sampleButton('File listing');
  first.unmount();
  const list = deferred<Awaited<ReturnType<typeof listProfilingRuns>>>();
  vi.mocked(listProfilingRuns).mockReturnValue(list.promise);
  render(<AdminMeasurementsPage />);
  await act(async () => {});

  vi.mocked(listMeasurements).mockReturnValue(new Promise(() => {}));
  vi.mocked(summarizeProfilingRun).mockReturnValue(new Promise(() => {}));
  await act(async () => list.resolve({ runs: [run({ run_id: 'run-2' }), run()] }));
  expect(vi.mocked(listMeasurements).mock.lastCall?.[0]).toMatchObject({ run_id: 'run-2' });
  expect(vi.mocked(summarizeProfilingRun).mock.lastCall?.[0]).toBe('run-2');
  expect(samples()).toBeVisible();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

describe('when the run read ahead is not the one to show', () => {
  type Runs = Awaited<ReturnType<typeof listProfilingRuns>>;

  /** A later visit, up to the list's answer; `drawn` is the samples as each commit shows them. */
  async function laterVisit() {
    const first = render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    first.unmount();
    const list = deferred<Runs>();
    vi.mocked(listProfilingRuns).mockReturnValue(list.promise);
    const drawn: string[] = [];
    const record = () => {
      const heading = screen.queryByRole('heading', { name: 'Samples' });
      if (heading) drawn.push(heading.closest('section')!.textContent!);
    };
    const visit = (
      <Profiler id="page" onRender={record}>
        <AdminMeasurementsPage />
      </Profiler>
    );
    return { list, drawn, visit };
  }

  // An effect that drops the old run's answer does so one commit late, after `act` has hidden it.
  it.each([
    ['a newer run has started', { runs: [run({ run_id: 'run-2' }), run()] }, 'run-2'],
    ['no run is left', { runs: [] }, undefined],
    ['the list cannot be read', new APIError('INTERNAL', 'No list today', 500), undefined],
  ])('draws none of its samples in any commit: %s', async (_when, answer, next) => {
    const { list, drawn, visit } = await laterVisit();
    render(visit);
    await act(async () => {});
    expect(vi.mocked(listMeasurements).mock.lastCall?.[0]).toMatchObject({ run_id: 'run-1' });
    expect(drawn).toEqual([]);

    vi.mocked(listMeasurements).mockResolvedValue(
      page({
        measurements: [row({ operation: 'terminal.open', request_kind: 'terminal.open' })],
      }),
    );
    await act(async () =>
      answer instanceof Error ? list.reject(answer) : list.resolve(answer as Runs),
    );
    await sampleButton('Terminal opening');
    expect(vi.mocked(listMeasurements).mock.lastCall?.[0].run_id).toBe(next);
    expect(drawn.length).toBeGreaterThan(1);
    expect(drawn.filter((text) => text.includes('File listing'))).toEqual([]);
  });

  it('draws no error about it in any commit once it has been deleted', async () => {
    const { list, drawn, visit } = await laterVisit();
    vi.mocked(listMeasurements).mockRejectedValue(new APIError('NOT_FOUND', 'No such run', 404));
    vi.mocked(summarizeProfilingRun).mockRejectedValue(
      new APIError('NOT_FOUND', 'No such run', 404),
    );
    render(visit);
    await act(async () => {});
    expect(drawn).toEqual([]);

    vi.mocked(listMeasurements).mockResolvedValue(page());
    vi.mocked(summarizeProfilingRun).mockResolvedValue({ groups: [group()] });
    await act(async () => list.resolve({ runs: [run({ run_id: 'run-0' })] }));
    await sampleButton('File listing');
    expect(vi.mocked(listMeasurements).mock.lastCall?.[0]).toMatchObject({ run_id: 'run-0' });
    expect(drawn.length).toBeGreaterThan(1);
    expect(drawn.filter((text) => text.includes('No such run'))).toEqual([]);
  });

  it('forgets it once the list names no run', async () => {
    const { list, visit } = await laterVisit();
    const second = render(visit);
    await act(async () => list.resolve({ runs: [] }));
    second.unmount();
    vi.mocked(listMeasurements).mockClear();
    vi.mocked(summarizeProfilingRun).mockClear();
    vi.mocked(listProfilingRuns).mockReturnValue(new Promise(() => {}));

    render(<AdminMeasurementsPage />);
    await act(async () => {});
    expect(listMeasurements).not.toHaveBeenCalled();
    expect(summarizeProfilingRun).not.toHaveBeenCalled();
  });
});

it('keeps the samples of every run on screen while Refresh reads a list that failed', async () => {
  vi.mocked(listProfilingRuns).mockRejectedValueOnce(new APIError('INTERNAL', 'No list', 500));
  render(<AdminMeasurementsPage />);
  const sample = await sampleButton('File listing');
  vi.mocked(listProfilingRuns).mockReturnValue(new Promise(() => {}));
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' })));
  expect(listProfilingRuns).toHaveBeenCalledTimes(2);
  expect(sample).toBeVisible();
});
