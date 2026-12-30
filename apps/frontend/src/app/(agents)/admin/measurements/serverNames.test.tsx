// @vitest-environment jsdom
// Wherever Measurements names a server, it is by the name that the Servers page has for it.
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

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
  getMeasurement: () => new Promise(() => {}),
  getMeasurementWriterStatus: () => new Promise(() => {}),
  getProfilingControl: vi.fn(),
}));

import {
  getProfilingControl,
  listMeasurements,
  listProfilingRuns,
  summarizeProfilingRun,
} from '@/lib/api/adminMeasurements';
import { getComputeServers } from '@/lib/api/compute';
import { serversNamed } from '@/test/compute';
import { control, controlRun } from '@/test/measurements';
import { search } from '../searchParamsTestFixtures';
import { catalogue, group, page, run, summary } from './measurementTestFixtures';
import AdminMeasurementsPage from './page';

beforeEach(() => {
  search.value = 'view=samples';
  vi.mocked(listProfilingRuns).mockResolvedValue(catalogue([run()]));
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockResolvedValue(summary([group()]));
  vi.mocked(getProfilingControl).mockResolvedValue(
    control({ status: 'on', run: controlRun(), run_active: true }),
  );
  vi.mocked(getComputeServers).mockResolvedValue(serversNamed({ 'host-a': 'oak' }));
});
afterEach(() => {
  cleanup();
  vi.mocked(getComputeServers).mockReset();
});

it('names the server of a run and of a sample, with its host ID on hover', async () => {
  render(<AdminMeasurementsPage />);
  const table = await screen.findByRole('table', { name: 'Samples' });
  const title = 'oak · host ID host-a';
  expect((await within(table).findAllByTitle(title)).at(-1)).toHaveTextContent('oak');
  // Of the samples' run, and of the one that collects now.
  expect(screen.getByText(/^Run .* · oak$/)).toBeInTheDocument();
  expect(screen.getAllByTitle(title).some((one) => !table.contains(one))).toBe(true);
  fireEvent.click(within(table).getByRole('button', { name: 'File listing' }));
  const drawer = screen.getByRole('dialog', { name: 'File listing' });
  expect(await within(drawer).findByTitle(title)).toHaveTextContent('oak');
  expect(screen.queryByText(/host-a/)).not.toBeInTheDocument();
});
