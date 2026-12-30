// @vitest-environment jsdom
// The samples stand under the timings, whose rows can be of any number, and wait for them unseen.
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { ABOVE_WAIT_MS } from '@/components/ui/BelowRead';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: () => new Promise(() => {}),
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
  type MeasurementSummaryResponse,
} from '@/lib/api/adminMeasurements';
import { deferred } from '@/test/deferred';
import { search } from '../searchParamsTestFixtures';
import { catalogue, group, page, run, summary } from './measurementTestFixtures';
import AdminMeasurementsPage from './page';

const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const samplesShown = () =>
  screen.getByRole('heading', { name: 'Samples' }).closest('.invisible') === null;

let timings: ReturnType<typeof deferred<MeasurementSummaryResponse>>;
beforeEach(async () => {
  vi.useFakeTimers();
  search.value = 'view=samples';
  timings = deferred();
  vi.mocked(listProfilingRuns).mockResolvedValue(catalogue([run()]));
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockReturnValue(timings.promise);
  render(<AdminMeasurementsPage />);
  await pass(100);
  expect(summarizeProfilingRun).toHaveBeenCalled();
  expect(samplesShown()).toBe(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it.each([
  ['are there', () => timings.resolve(summary([group()]))],
  ['cannot be read', () => timings.reject(new APIError('INTERNAL', 'No timings today', 500))],
])('are shown as soon as the timings %s', async (_when, answer) => {
  answer();
  await pass(0);
  expect(samplesShown()).toBe(true);
});

it('are shown after a while without the timings, and stay when those come', async () => {
  await pass(ABOVE_WAIT_MS);
  expect(samplesShown()).toBe(true);
  timings.resolve(summary([group()]));
  await pass(0);
  expect(screen.getAllByRole('button', { name: 'File listing' })).toHaveLength(3);
  expect(samplesShown()).toBe(true);
});
