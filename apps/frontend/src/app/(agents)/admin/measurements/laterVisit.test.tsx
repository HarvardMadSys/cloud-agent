// @vitest-environment jsdom
// A later visit to Measurements’ samples opens with what the last one read, while it reads again.
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { Profiler } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: () => new Promise(() => {}),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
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
import { search } from '../searchParamsTestFixtures';
import { catalogue, group, page, row, run, summary } from './measurementTestFixtures';
import AdminMeasurementsPage from './page';

beforeEach(() => {
  vi.clearAllMocks();
  search.value = 'view=samples';
  vi.mocked(listProfilingRuns).mockResolvedValue(catalogue([run()]));
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockResolvedValue(summary([group()]));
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
  return within(await within(samples()).findByRole('table')).findByRole('button', { name: label });
}

type Runs = Awaited<ReturnType<typeof listProfilingRuns>>;

/** A second visit. `drawn` is what each commit shows of the timings and of the samples. */
async function laterVisit() {
  const first = render(<AdminMeasurementsPage />);
  await sampleButton('File listing');
  first.unmount();
  const list = deferred<Runs>();
  vi.mocked(listProfilingRuns).mockReturnValue(list.promise);
  const drawn = { Timings: [] as string[], Samples: [] as string[] };
  const record = () => {
    for (const name of ['Timings', 'Samples'] as const) {
      const heading = screen.queryByRole('heading', { name });
      // The views of the samples name every operation.
      const views = heading?.closest('section')!.querySelector('[role="group"]')?.textContent ?? '';
      if (heading) drawn[name].push(heading.closest('section')!.textContent!.replace(views, ''));
    }
  };
  const visit = () =>
    render(
      <Profiler id="page" onRender={record}>
        <AdminMeasurementsPage />
      </Profiler>,
    );
  return { list, drawn, visit };
}

it('shows the timings and samples of the last visit at once, and reads them and the list again', async () => {
  const { visit } = await laterVisit();
  vi.mocked(listMeasurements)
    .mockClear()
    .mockReturnValue(new Promise(() => {}));
  vi.mocked(summarizeProfilingRun)
    .mockClear()
    .mockReturnValue(new Promise(() => {}));
  visit();
  expect(
    within(within(samples()).getByRole('table')).getByRole('button', { name: 'File listing' }),
  ).toBeVisible();
  expect(within(timings()).getByRole('table')).toBeVisible();
  await act(async () => {});
  expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({ run_id: 'run-1' });
  expect(vi.mocked(summarizeProfilingRun).mock.calls[0][0]).toBe('run-1');
});

// An effect that drops the old run's answer does so one commit late, after `act` has hidden it.
it.each([
  ['a newer run has started', catalogue([run({ run_id: 'run-2' }), run()]), 'run-2'],
  ['no run is left', catalogue([]), undefined],
])('draws none of its samples in any commit once %s', async (_when, answer, next) => {
  const { list, drawn, visit } = await laterVisit();
  visit();
  await act(async () => {});
  vi.mocked(listMeasurements).mockResolvedValue(
    page({ measurements: [row({ operation: 'terminal.open', request_kind: 'terminal.open' })] }),
  );
  drawn.Samples.length = 0;
  await act(async () => list.resolve(answer as Runs));
  await sampleButton('Terminal opening');
  expect(vi.mocked(listMeasurements).mock.lastCall?.[0].run_id).toBe(next);
  expect(drawn.Samples.length).toBeGreaterThan(1);
  expect(drawn.Samples.filter((text) => text.includes('File listing'))).toEqual([]);
});

it('goes on showing the run when the list cannot be read, and says so', async () => {
  const { list, visit } = await laterVisit();
  visit();
  await act(async () => list.reject(new APIError('INTERNAL', 'No list today', 500)));
  expect(
    await screen.findByText(
      'The list of runs could not be read again. No list today. The runs below are from the previous read.',
    ),
  ).toBeVisible();
  expect(
    within(within(samples()).getByRole('table')).getByRole('button', { name: 'File listing' }),
  ).toBeVisible();
});

it('draws no error about a run in any commit once it has been deleted', async () => {
  const { list, drawn, visit } = await laterVisit();
  vi.mocked(listMeasurements).mockRejectedValue(new APIError('NOT_FOUND', 'No such run', 404));
  vi.mocked(summarizeProfilingRun).mockRejectedValue(new APIError('NOT_FOUND', 'No such run', 404));
  visit();
  await act(async () => {});
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockResolvedValue(summary([group()]));
  await act(async () => list.resolve(catalogue([run({ run_id: 'run-0' })])));
  await sampleButton('File listing');
  expect(vi.mocked(listMeasurements).mock.lastCall?.[0]).toMatchObject({ run_id: 'run-0' });
  expect(drawn.Samples.length).toBeGreaterThan(1);
  for (const texts of Object.values(drawn))
    expect(texts.filter((text) => text.includes('No such run'))).toEqual([]);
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
