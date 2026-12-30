// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  MeasurementDetail,
  MeasurementRecord,
  ProfilingControlSnapshot,
  ProfilingControlStatus,
} from '@/lib/api/adminMeasurements';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
// The mapper from checkboxes to operation names is under test, so it stays real.
vi.mock('@/lib/api/adminMeasurements', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/adminMeasurements')>();
  return {
    ...actual,
    listProfilingRuns: vi.fn(),
    listMeasurements: vi.fn(),
    summarizeProfilingRun: vi.fn(),
    getMeasurement: vi.fn(),
    getMeasurementWriterStatus: vi.fn(),
    getProfilingControl: vi.fn(),
    startProfilingRun: vi.fn(),
    stopProfilingRun: vi.fn(),
  };
});
vi.mock('@/lib/api/admin', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/admin')>();
  return { ...actual, getAgentRunnerHosts: vi.fn() };
});

import { getAgentRunnerHosts } from '@/lib/api/admin';
import {
  getMeasurement,
  getMeasurementWriterStatus,
  getProfilingControl,
  listMeasurements,
  listProfilingRuns,
  startProfilingRun,
  stopProfilingRun,
  summarizeProfilingRun,
} from '@/lib/api/adminMeasurements';
import { openAbout } from '../aboutTestFixtures';
import {
  catalogue,
  group,
  host,
  page,
  row,
  run,
  summary,
  writerStatus,
} from './measurementTestFixtures';
import { accepted, control, controlRun } from '@/test/measurements';
import { deferred } from '@/test/deferred';
import { STALLED_READ_MS } from '@/lib/usePoll';
import AdminMeasurementsPage from './page';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { runnerPool } from '@/test/runnerPool';
import { inTimeZone } from '@/test/timeZone';
import { search } from '../searchParamsTestFixtures';

// The page says its times in the viewer's zone; these tests view it from New York.
inTimeZone('America/New_York');

function record(overrides: Partial<MeasurementRecord> = {}): MeasurementRecord {
  return {
    coverage_scope: 'server_request',
    outcome: 'completed',
    duration_us: 2500,
    collection_complete: true,
    stages: [
      { stage: 'resolve', start_offset_us: 0, duration_us: 500 },
      {
        stage: 'read',
        start_offset_us: 500,
        duration_us: 2000,
        children: [
          { stage: 'sandbox_manager.fetch', duration_us: 1800, source: 'sandbox_manager' },
        ],
      },
    ],
    ...overrides,
  };
}

function detail(overrides: Partial<MeasurementDetail> = {}): MeasurementDetail {
  return { ...row(), record: record(), payload_hash: 'sha256:abc', ...overrides };
}

beforeEach(() => {
  vi.clearAllMocks();
  search.value = 'view=samples';
  vi.mocked(listProfilingRuns).mockResolvedValue(catalogue([run()]));
  vi.mocked(listMeasurements).mockResolvedValue(page());
  vi.mocked(summarizeProfilingRun).mockResolvedValue(summary([group()]));
  vi.mocked(getMeasurement).mockResolvedValue(detail());
  vi.mocked(getMeasurementWriterStatus).mockResolvedValue(writerStatus());
  vi.mocked(getProfilingControl).mockResolvedValue(control());
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({ hosts: [host({ host: 'host-a' }), host({ host: 'host-b' })] }),
  );
});
afterEach(cleanup);

describe('admin measurements page', () => {
  async function timings(): Promise<HTMLElement> {
    return (await screen.findByRole('heading', { name: 'Timings' })).closest('section')!;
  }

  /** The samples, which are drawn once it is known which run they are of. */
  async function drawnSamples(): Promise<HTMLElement> {
    return (await screen.findByRole('heading', { name: 'Samples' })).closest('section')!;
  }

  function samples(): HTMLElement {
    return screen.getByRole('heading', { name: 'Samples' }).closest('section')!;
  }

  /** The name of a sample's row. The views over the table have the same words. */
  async function sampleButton(label: string): Promise<HTMLElement> {
    const table = await within(await drawnSamples()).findByRole('table', { name: 'Samples' });
    return within(table).findByRole('button', { name: label });
  }

  function chooseOperation(name: string): void {
    const views = within(samples()).getByRole('group', { name: 'Show' });
    fireEvent.click(within(views).getByRole('button', { name }));
  }

  it('reads the newest run, its timings and its samples, says they are server-side, and counts what the summary left out', async () => {
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');

    expect(vi.mocked(listProfilingRuns).mock.calls[0][0]).toEqual({ limit: 50 });
    expect(vi.mocked(summarizeProfilingRun).mock.calls[0][0]).toBe('run-1');
    expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({ run_id: 'run-1' });
    expect(getMeasurement).not.toHaveBeenCalled();

    expect(openAbout('Measurements')).toHaveTextContent(/none of these is the wait a user saw/);
    expect(within(await timings()).getByText('Run Sep 17, 6:00 AM EDT · host-a')).toHaveAttribute(
      'title',
      'run-1',
    );
    const heads = within(await timings()).getAllByRole('columnheader');
    expect(heads.map((head) => head.textContent)).toEqual([
      'Operation',
      'Samples',
      'Shortest',
      'Median',
      '95th percentile',
      'Longest',
    ]);
    const summary = (
      await within(await timings()).findByRole('button', { name: 'File listing' })
    ).closest('tr')!;
    const cells = within(summary).getAllByRole('cell');
    expect(cells.map((cell) => cell.textContent)).toEqual([
      '30 (5 not counted)',
      '500 µs',
      '2.5 ms',
      '9 ms',
      '20 ms',
    ]);
    expect(within(cells[0]).getByText('(5 not counted)')).toHaveAttribute(
      'title',
      expect.stringMatching(
        /3 with collection incomplete, 2 not successful.*one sample can be both/,
      ),
    );
    expect(within(cells[3]).getByText('9 ms')).toHaveAttribute('title', '9,000 µs');
    // What a phone has no columns for stands under the name.
    expect(within(summary).getByRole('rowheader')).toHaveTextContent(
      'File listing30 samples (5 not counted)Shortest 500 µs, 95th percentile 9 ms',
    );

    expect(screen.queryByText(/lost on this server/)).not.toBeInTheDocument();
  });

  it('reads no samples until it knows which run is the newest', async () => {
    let answer: (value: Awaited<ReturnType<typeof listProfilingRuns>>) => void = () => {};
    vi.mocked(listProfilingRuns).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    render(<AdminMeasurementsPage />);
    await act(async () => {});
    // Reading every run first would flash a list the page is not about.
    expect(listMeasurements).not.toHaveBeenCalled();

    await act(async () => answer(catalogue([run({ run_id: 'run-7' })])));
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(1));
    expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({ run_id: 'run-7' });
  });

  it('reads every run for a link that names records, and shows what narrows it', async () => {
    search.value = 'job_id=ajob_1&attempt_id=42';
    render(<AdminMeasurementsPage />);
    await within(await drawnSamples()).findByText('From every run');

    expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({
      job_id: 'ajob_1',
      attempt_id: 42,
    });
    expect(vi.mocked(listMeasurements).mock.calls[0][0].run_id).toBeUndefined();
    expect(summarizeProfilingRun).not.toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: 'Timings' })).not.toBeInTheDocument();
    expect(within(samples()).getByText('#42')).toBeInTheDocument();
    expect(within(samples()).getByText('ajob_1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Startup' }));
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(2));
    expect(vi.mocked(listMeasurements).mock.calls[1][0]).toMatchObject({ job_id: 'ajob_1' });
    expect(vi.mocked(listMeasurements).mock.calls[1][0].attempt_id).toBeUndefined();

    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Turn' }));
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(3));
    expect(vi.mocked(listMeasurements).mock.calls[2][0]).toMatchObject({ run_id: 'run-1' });
    await waitFor(() => expect(summarizeProfilingRun).toHaveBeenCalledTimes(1));
  });

  it('reads nothing at all for a link it cannot serve, rather than widening it', async () => {
    search.value = 'run=run-1&host=host-a';
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminMeasurementsPage />);
    await screen.findByText(/Unsupported filter: host\. Nothing was read\./);
    expect(listProfilingRuns).not.toHaveBeenCalled();
    expect(listMeasurements).not.toHaveBeenCalled();
    await act(async () => {});
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole('link', { name: 'Show all measurements' })).toHaveAttribute(
      'href',
      '/admin/measurements?view=samples',
    );
    replace.mockRestore();
  });

  it('refuses an attempt_id link it cannot serve, before reading anything', async () => {
    search.value = 'attempt_id=latest';
    render(<AdminMeasurementsPage />);
    await screen.findByText(/not an attempt number/);
    expect(listMeasurements).not.toHaveBeenCalled();
  });

  it('names each sample by what it measured, and flags only the ones that need a look', async () => {
    vi.mocked(listMeasurements).mockResolvedValue(
      page({
        measurements: [
          row({
            measurement_id: 'msm_start',
            operation: 'attempt.startup',
            request_kind: 'attempt.startup',
            coverage_scope: 'host_startup',
            startup_path: 'new_group',
            outcome: 'dispatched',
            duration_us: 12_401_792,
          }),
          row({ measurement_id: 'msm_failed', outcome: 'failed' }),
          row({
            measurement_id: 'msm_partial',
            operation: 'files.open',
            request_kind: 'files.read',
            collection_complete: false,
          }),
        ],
        count: 3,
      }),
    );
    render(<AdminMeasurementsPage />);
    const startup = await sampleButton('Sandbox startup · new sandbox');
    const row1 = startup.closest('tr')!;
    expect(within(row1).getByText('12.40 s')).toHaveAttribute('title', '12,401,792 µs');
    const result = (name: HTMLElement) =>
      within(name.closest('tr')!).getAllByRole('cell')[1].textContent;
    expect(result(startup)).toBe('OK');
    expect(result(await sampleButton('File listing'))).toBe('Failed');
    expect(result(await sampleButton('File opening · read file'))).toBe('Partly measured');
  });

  it('filters by operation and writes the selection to the address bar', async () => {
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');

    chooseOperation('File opening');
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(2));
    expect(vi.mocked(listMeasurements).mock.calls[1][0]).toMatchObject({
      run_id: 'run-1',
      operation: ['files.open'],
    });
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(String(replace.mock.calls.at(-1)?.[2])).toBe('?operation=files.open');
    expect(summarizeProfilingRun).toHaveBeenCalledTimes(1);
    replace.mockRestore();
  });

  it('shows several linked operations rather than pretending to one of them', async () => {
    search.value = 'operation=files.list&operation=files.open';
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    const views = within(samples()).getByRole('group', { name: 'Show' });
    for (const view of within(views).getAllByRole('button'))
      expect(view).toHaveAttribute('aria-pressed', 'false');
    expect(within(samples()).getByText('File listing, File opening')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Operation' }));
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(2));
    expect(vi.mocked(listMeasurements).mock.calls[1][0].operation).toEqual([]);
    expect(within(views).getByRole('button', { name: 'All' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('opens the samples of a row of the timings, of its operation and request alone', async () => {
    const dims = { operation: 'files.open', request_kind: 'files.read' };
    vi.mocked(summarizeProfilingRun).mockResolvedValue(
      summary([group(), group({ ...dims, group: { ...group().group, ...dims } })]),
    );
    search.value = 'outcome=failed&operation=files.list';
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    fireEvent.click(
      within(await timings()).getByRole('button', { name: 'File opening · read file' }),
    );
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(2));
    const asked = vi.mocked(listMeasurements).mock.calls[1][0];
    expect(asked).toMatchObject({
      run_id: 'run-1',
      operation: ['files.open'],
      request_kind: ['files.read'],
    });
    expect(asked.outcome).toBeUndefined();
    expect(within(samples()).getByRole('heading', { name: 'Samples' })).toHaveFocus();
    await waitFor(() =>
      expect(String(replace.mock.calls.at(-1)?.[2])).toBe(
        '?operation=files.open&request_kind=files.read',
      ),
    );
    replace.mockRestore();
  });

  it('names what tells two rows of the timings apart, and says that their samples are of both', async () => {
    const startup = {
      ...group().group,
      operation: 'attempt.startup',
      request_kind: 'attempt.startup',
      coverage_scope: 'host_startup',
      startup_path: 'new_group',
      runtime_id: 'claude-code',
    };
    vi.mocked(summarizeProfilingRun).mockResolvedValue(
      summary(
        ['2.1.0', '2.2.0'].map((runtime_version) =>
          group({ operation: 'attempt.startup', group: { ...startup, runtime_version } }),
        ),
      ),
    );
    render(<AdminMeasurementsPage />);
    const rows = within(await timings());
    const name = 'Sandbox startup · new sandbox, claude-code';
    await rows.findByRole('button', { name: `${name} 2.1.0` });
    const words = 'From every startup path, agent and profile';
    expect(within(await drawnSamples()).queryByText(words)).not.toBeInTheDocument();
    fireEvent.click(rows.getByRole('button', { name: `${name} 2.2.0` }));
    expect(await within(samples()).findByText(words)).toBeInTheDocument();
  });

  it('opens a sample in a drawer, with where its time went, without re-reading the list', async () => {
    const push = vi.spyOn(window.history, 'pushState');
    render(<AdminMeasurementsPage />);
    fireEvent.click(await sampleButton('File listing'));

    // What the list knows is there at once.
    const drawer = screen.getByRole('dialog', { name: 'File listing' });
    expect(within(drawer).getByText('host-a')).toBeInTheDocument();
    expect(within(drawer).getByText('OK')).toBeInTheDocument();
    const timeline = await within(drawer).findByRole('table', { name: 'Where the time went' });
    expect(vi.mocked(getMeasurement).mock.calls[0][0]).toBe('msm_1');
    expect(listMeasurements).toHaveBeenCalledTimes(1);
    // An entry of the history of its own, so that Back closes it.
    await waitFor(() => expect(String(push.mock.calls.at(-1)?.[2])).toBe('?measurement=msm_1'));

    expect(
      within(drawer).getByText('From the request being authorized to its result being ready'),
    ).toBeInTheDocument();
    expect(openAbout('Where the time went')).toHaveTextContent(/^Server request\./);
    expect(within(timeline).getByRole('rowheader', { name: 'Resolve' })).toBeInTheDocument();
    const read = within(timeline).getByRole('rowheader', { name: 'Read' }).closest('tr')!;
    expect(within(read).getByText('2 ms')).toBeInTheDocument();
    expect(within(read).getByText('80%')).toBeInTheDocument();
    const fetch = within(timeline).getByText('Sandbox Manager fetch').closest('tr')!;
    expect(within(fetch).getByText('· Sandbox Manager')).toBeInTheDocument();
    expect(within(fetch).getByText('1.8 ms')).toBeInTheDocument();
    // It has no share of the total, and no place in it.
    expect([...fetch.querySelectorAll('td')].at(-1)).toHaveTextContent('');
    expect(fetch.querySelector('[aria-hidden]')).toBeNull();
    expect(read.querySelector('[aria-hidden]')).not.toBeNull();
    expect(within(timeline).getByRole('rowheader', { name: 'Total' })).toBeInTheDocument();
    expect(screen.getByText('Raw record')).toBeInTheDocument();
    expect(screen.getByText(/"payload_hash": "sha256:abc"/)).not.toBeVisible();

    const back = vi.spyOn(window.history, 'back').mockImplementation(() => {});
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(back).toHaveBeenCalledTimes(1);
    expect(await sampleButton('File listing')).toHaveFocus();
    back.mockRestore();
    push.mockRestore();
  });

  it('lists every reason a sample is partial, and marks a floor as a floor', async () => {
    vi.mocked(getMeasurement).mockResolvedValue(
      detail({
        collection_complete: false,
        outcome: 'failed',
        record: record({
          collection_complete: false,
          outcome: 'failed',
          failure_stage: 'sandbox.start',
          missing_fragments: ['sandbox_manager:call-2:sandbox.start'],
          missing_producers: ['sandbox_manager'],
          truncated_fragments: ['sandbox_manager:call-1'],
          stages: [
            {
              stage: 'sandbox.start',
              start_offset_us: 0,
              duration_us: 2500,
              children: [
                {
                  stage: 'sandbox_manager.wake',
                  duration_us: 900,
                  source: 'sandbox_manager',
                  outcome: 'failed',
                  truncated: true,
                },
              ],
            },
          ],
        }),
      }),
    );
    search.value = 'measurement=msm_1';
    render(<AdminMeasurementsPage />);

    const notice = await screen.findByRole('alert');
    expect(within(notice).getByText(/Collection did not close/)).toBeInTheDocument();
    expect(within(notice).getByText(/Failed at stage “sandbox.start”/)).toBeInTheDocument();
    expect(within(notice).getByText(/sandbox_manager:call-1/)).toBeInTheDocument();
    expect(
      within(notice).getByText(/never answered: sandbox_manager:call-2:sandbox.start/),
    ).toBeInTheDocument();
    expect(within(notice).getByText(/never reported: Sandbox Manager/)).toBeInTheDocument();
    const timeline = screen.getByRole('table', { name: 'Where the time went' });
    const wake = within(timeline).getByText('Sandbox Manager wake').closest('tr')!;
    expect(within(wake).getByText('Failed')).toBeInTheDocument();
    expect(within(wake).getByText('900 µs')).toHaveAttribute(
      'title',
      expect.stringMatching(/a floor/),
    );
  });

  it('links a sample to its conversation and turn, and a terminal opening to its other requests', async () => {
    vi.mocked(listMeasurements).mockResolvedValue(
      page({
        measurements: [
          row({
            measurement_id: 'msm_t',
            interaction_id: 'aint_1',
            operation: 'terminal.open',
            request_kind: 'terminal.create',
          }),
        ],
      }),
    );
    vi.mocked(getMeasurement).mockResolvedValue(
      detail({
        measurement_id: 'msm_t',
        interaction_id: 'aint_1',
        operation: 'terminal.open',
        request_kind: 'terminal.create',
      }),
    );
    render(<AdminMeasurementsPage />);
    fireEvent.click(await sampleButton('Terminal opening · create terminal'));

    const linked = (label: string) =>
      within(screen.getByText(label, { selector: 'dt' }).parentElement!).getByRole('link');
    expect(linked('Task')).toHaveAttribute('href', '/admin/sessions/athr_1');
    expect(linked('Task')).toHaveTextContent('athr_1');
    expect(linked('Turn')).toHaveAttribute('href', '/admin/runs/ajob_1');
    expect(linked('Turn')).toHaveTextContent('ajob_1');
    expect(screen.queryByText(/Attempt/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Every request of this terminal opening' }));
    await waitFor(() => expect(listMeasurements).toHaveBeenCalledTimes(2));
    expect(vi.mocked(listMeasurements).mock.calls[1][0]).toMatchObject({
      run_id: 'run-1',
      interaction_id: 'aint_1',
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(within(samples()).getByText('aint_1')).toBeInTheDocument();
    expect(
      within(samples()).getByRole('button', { name: 'Remove the filter Interaction' }),
    ).toBeInTheDocument();
    // Of this run still, so its timings stay.
    expect(within(samples()).queryByText('From every run')).not.toBeInTheDocument();
    expect(await timings()).toBeInTheDocument();
  });

  it('opens a sample a link names even when it is not on the page it read', async () => {
    const read = deferred<MeasurementDetail>();
    vi.mocked(getMeasurement).mockReturnValue(read.promise);
    search.value = 'measurement=msm_9';
    render(<AdminMeasurementsPage />);
    const drawer = await screen.findByRole('dialog', { name: 'Sample msm_9' });
    expect(within(drawer).getByRole('status')).toHaveTextContent('Loading the sample…');
    await act(async () =>
      read.resolve(detail({ measurement_id: 'msm_9', operation: 'files.open' })),
    );
    expect(drawer).toHaveAccessibleName('File opening · files.list');
    await screen.findByRole('table', { name: 'Where the time went' });
    expect(vi.mocked(getMeasurement).mock.calls[0][0]).toBe('msm_9');

    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    // The timings have a row of that name too.
    expect(await sampleButton('File listing')).toHaveFocus();
  });

  it('gives the focus to the heading of the samples where a linked one has none beside it', async () => {
    vi.mocked(listMeasurements).mockResolvedValue(page({ measurements: [] }));
    search.value = 'measurement=msm_9';
    render(<AdminMeasurementsPage />);
    const drawer = await screen.findByRole('dialog');
    await screen.findByText(/^No samples yet\./);
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(within(samples()).getByRole('heading', { name: 'Samples' })).toHaveFocus();
  });

  it('follows the address bar when a link changes it', async () => {
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    search.set('measurement=msm_1');
    await screen.findByRole('table', { name: 'Where the time went' });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(getMeasurement).toHaveBeenCalledTimes(1);
    expect(listMeasurements).toHaveBeenCalledTimes(1);
    expect(listProfilingRuns).toHaveBeenCalledTimes(1);
  });

  it('says there are no samples rather than showing a zero', async () => {
    vi.mocked(listMeasurements).mockResolvedValue(
      page({ measurements: [], count: 0, empty_reason: 'no stored samples match this selection' }),
    );
    render(<AdminMeasurementsPage />);
    const empty = await within(await drawnSamples()).findByText(
      'No samples yet. While measurement is on, opening a terminal or browsing files adds them.',
    );
    expect(empty.closest('[title]')).toHaveAttribute(
      'title',
      'no stored samples match this selection',
    );
    expect(screen.queryByText('0 µs')).not.toBeInTheDocument();

    chooseOperation('File opening');
    expect(await within(samples()).findByText('No samples match')).toBeInTheDocument();
    fireEvent.click(within(samples()).getByRole('button', { name: 'Clear filters' }));
    expect(await within(samples()).findByText(/No samples yet\./)).toBeInTheDocument();
  });

  it('loads more samples after the last one it has', async () => {
    vi.mocked(listMeasurements)
      .mockResolvedValueOnce(page({ next_cursor: 'msm_1' }))
      .mockResolvedValueOnce(
        page({
          measurements: [
            row({ measurement_id: 'msm_2', operation: 'files.open', request_kind: 'files.open' }),
          ],
          next_cursor: null,
        }),
      );
    render(<AdminMeasurementsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more samples' }));
    await sampleButton('File opening');
    expect(vi.mocked(listMeasurements).mock.calls[1][0]).toMatchObject({
      run_id: 'run-1',
      after: 'msm_1',
    });
    expect(await sampleButton('File listing')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show more samples' })).not.toBeInTheDocument();
  });

  it('renders a percentile with nothing to compute from as a dash, and flags small samples', async () => {
    vi.mocked(summarizeProfilingRun).mockResolvedValue(
      summary([
        group({ eligible_count: 0, p50_us: null, p95_us: null, min_us: null, max_us: null }),
      ]),
    );
    render(<AdminMeasurementsPage />);
    const row = (
      await within(await timings()).findByRole('button', { name: 'File listing' })
    ).closest('tr')!;
    const dashes = within(row)
      .getAllByRole('cell')
      .flatMap((cell) => within(cell).queryAllByText('—'));
    expect(dashes).toHaveLength(4);
    expect(dashes[0]).toHaveAttribute('title', expect.stringMatching(/nothing to compute/));
    expect(openAbout('Measurements')).toHaveTextContent(
      'With fewer than 20 counted samples a median or 95th percentile is only a rough figure.',
    );
    expect(openAbout('Timings')).toHaveTextContent('95% were faster than the 95th percentile.');
  });

  it('offers the other runs when there are several, and reads the one picked', async () => {
    vi.mocked(listProfilingRuns).mockResolvedValue(
      catalogue([
        run({ run_id: 'run-2', created_at: '2026-09-18T09:30:00Z', target: {} }),
        run({ run_id: 'run-1' }),
      ]),
    );
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminMeasurementsPage />);
    const picker = await within(await timings()).findByLabelText('Run');
    expect(picker).toHaveTextContent('Sep 18, 5:30 AM EDT · all servers');
    expect(vi.mocked(summarizeProfilingRun).mock.calls[0][0]).toBe('run-2');

    chooseOption(picker, 'Sep 17, 6:00 AM EDT · host-a');
    await waitFor(() => expect(summarizeProfilingRun).toHaveBeenCalledTimes(2));
    expect(vi.mocked(summarizeProfilingRun).mock.calls[1][0]).toBe('run-1');
    await waitFor(() =>
      expect(vi.mocked(listMeasurements).mock.calls.at(-1)?.[0]).toMatchObject({ run_id: 'run-1' }),
    );
    await waitFor(() => expect(String(replace.mock.calls.at(-1)?.[2])).toBe('?run=run-1'));
    replace.mockRestore();
  });

  it('shows lost samples only when this server lost some', async () => {
    vi.mocked(getMeasurementWriterStatus).mockResolvedValue(
      writerStatus({ dropped_full: 2, dropped_timeout: 1 }),
    );
    render(<AdminMeasurementsPage />);
    const lost = await screen.findByText(/3 samples were lost on this server/);
    expect(lost).toHaveTextContent(/: 2 dropped with the queue full, 1 timed out\.$/);
    expect(lost).toHaveAttribute('title', expect.stringMatching(/not across every replica/));
  });

  it('reports a revoked session instead of keeping the records it already read', async () => {
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    vi.mocked(listMeasurements).mockRejectedValueOnce(new APIError('INVALID_TOKEN', 'no', 403));
    chooseOperation('File opening');
    await screen.findByText('Admin access required');
    expect(screen.queryByRole('button', { name: 'File listing' })).not.toBeInTheDocument();
  });

  it('shows a failed refresh as an error and keeps the previous read', async () => {
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    vi.mocked(listMeasurements).mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await within(samples()).findByText(/^Could not refresh\. Showing \d\d:\d\d\.$/);
    expect(
      within(samples()).getByText('Server error. Please try again in a moment'),
    ).toBeInTheDocument();
    expect(await sampleButton('File listing')).toBeInTheDocument();
    fireEvent.click(within(samples()).getByRole('button', { name: 'Try again' }));
    await waitFor(() =>
      expect(within(samples()).queryByText(/^Could not refresh/)).not.toBeInTheDocument(),
    );
  });

  it('drops the previous list when a new filter’s read fails, rather than showing it under the new one', async () => {
    render(<AdminMeasurementsPage />);
    await sampleButton('File listing');
    vi.mocked(listMeasurements).mockRejectedValueOnce(new APIError('list_failed', 'boom', 500));
    chooseOperation('File opening');
    await within(samples()).findByText('boom');
    expect(within(samples()).getByText('Could not load samples.')).toBeInTheDocument();
    expect(within(samples()).queryByRole('table')).not.toBeInTheDocument();
    expect(within(samples()).queryByText(/Could not refresh/)).not.toBeInTheDocument();
  });

  it('re-reads every panel on Refresh without losing the selection', async () => {
    search.value = 'run=run-1&operation=files.list&measurement=msm_1';
    render(<AdminMeasurementsPage />);
    await screen.findByRole('table', { name: 'Where the time went' });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(listProfilingRuns).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(summarizeProfilingRun).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(getMeasurement).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(getMeasurementWriterStatus).toHaveBeenCalledTimes(2));
    expect(vi.mocked(listMeasurements).mock.calls.at(-1)?.[0]).toMatchObject({
      run_id: 'run-1',
      operation: ['files.list'],
    });
  });
});

describe('measurement collection control', () => {
  /** A command writes this and the next poll reads it back. */
  let live: ProfilingControlSnapshot;

  beforeEach(() => {
    live = control();
    vi.mocked(getProfilingControl).mockImplementation(async () => live);
  });

  /** The page's title with the state, the switch, what is collected, and what is said of them. */
  function card(): HTMLElement {
    const title = screen.getByRole('heading', { level: 1, hidden: true });
    return title.closest('header')!.parentElement!.parentElement!;
  }

  /** The switch, beside Refresh. The page's two views stand in the same head. */
  function switches(): HTMLElement[] {
    const all = within(card()).queryAllByRole('button', { hidden: true });
    return all.filter((button) => !button.matches('[aria-label], [aria-label="Views"] *'));
  }

  function dialog(): HTMLElement {
    return screen.getByRole('dialog', { name: 'Turn on measurement' });
  }

  const server = () => within(dialog()).getByLabelText('Server');

  async function openForm(): Promise<void> {
    fireEvent.click(await screen.findByRole('button', { name: 'Turn on' }));
    await waitFor(() => expect(optionNames(server())).toContain('host-a'));
  }

  function submit(): void {
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Turn on' }));
  }

  it('says off and offers exactly one button, labelled Turn on, with the sync note in a tooltip and no diagnostics', async () => {
    render(<AdminMeasurementsPage />);
    await screen.findByRole('button', { name: 'Turn on' });

    expect(within(card()).getByText('Off')).toBeInTheDocument();
    expect(switches()).toHaveLength(1);

    expect(within(card()).getByText('Off').parentElement).toHaveAttribute(
      'title',
      expect.stringMatching(/^The configuration reaches .*allow up to 30 seconds.*\.$/),
    );
    expect(within(card()).queryByText(/allow up to 30 seconds/)).not.toBeInTheDocument();

    expect(card().querySelector('details')).toBeNull();
    expect(within(card()).queryByText('Mode')).not.toBeInTheDocument();
    expect(within(card()).queryByText('Revision')).not.toBeInTheDocument();
    expect(within(card()).queryByText('producer_instance')).not.toBeInTheDocument();
  });

  it.each<[ProfilingControlStatus, RegExp]>([
    ['unavailable', /not set up to switch it on here/],
    ['unmanaged', /^Set by deployment configuration$/],
  ])('renders %s without a button at all, and says why', async (status, reason) => {
    // What the control plane answers for a deployment it cannot command.
    live = control({
      configured: false,
      status,
      operations: { selectable: {}, all: [] },
      bounds: {},
    });
    render(<AdminMeasurementsPage />);
    await within(card()).findByText(reason);

    if (status === 'unavailable')
      expect(within(card()).getByText('Unavailable')).toBeInTheDocument();
    expect(within(card()).queryByText('Off')).not.toBeInTheDocument();
    expect(switches()).toHaveLength(0);
  });

  it('asks in a dialog on Turn on, with every group on, no server chosen, and only enrolled online ones offered', async () => {
    vi.mocked(getAgentRunnerHosts).mockResolvedValue(
      runnerPool({
        hosts: [
          host({ host: 'host-a' }),
          host({ host: 'host-b' }),
          host({ host: 'old-runner', status: 'offline' }),
          host({ host: 'not-enrolled', enrolled: false }),
          host({ host: 'draining-runner', status: 'draining' }),
        ],
      }),
    );
    render(<AdminMeasurementsPage />);
    await openForm();

    expect(startProfilingRun).not.toHaveBeenCalled();
    expect(screen.getByRole('checkbox', { name: 'Terminal opening' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'File access' })).toBeChecked();
    expect(server()).toHaveTextContent('Choose a server…');
    expect(screen.queryByLabelText('Duration')).not.toBeInTheDocument();
    // A draining runner is still offered.
    const hosts = optionNames(server());
    expect(hosts).toEqual([
      'Choose a server…',
      'All servers',
      'draining-runner',
      'host-a',
      'host-b',
    ]);
    expect(hosts).not.toContain('old-runner');
    expect(hosts).not.toContain('not-enrolled');
  });

  it('turns on the chosen operations until turned off, with the revision it read', async () => {
    vi.mocked(startProfilingRun).mockImplementation(async () => {
      live = control({
        revision: 4,
        status: 'on',
        run_active: true,
        run: controlRun({
          operations: ['files.list', 'files.open'],
          expires_at: null,
          seconds_remaining: 0,
        }),
        stored_samples: 0,
      });
      return accepted(live);
    });
    render(<AdminMeasurementsPage />);
    await openForm();

    chooseOption(server(), 'host-a');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Terminal opening' }));
    submit();

    await waitFor(() => expect(startProfilingRun).toHaveBeenCalledTimes(1));
    const body = vi.mocked(startProfilingRun).mock.calls[0][0];
    expect(body.operations).toEqual(['files.list', 'files.open']);
    expect(body.target).toEqual({ host: 'host-a' });
    expect(body.duration_seconds).toBeNull();
    expect(body.expected_revision).toBe(3);
    expect(typeof body.request_id).toBe('string');
    expect(body.request_id.length).toBeGreaterThan(0);

    expect(await within(card()).findByText('On')).toBeInTheDocument();
    expect(within(card()).getByText('File access')).toBeInTheDocument();
    expect(within(card()).getByText('host-a')).toBeInTheDocument();
    expect(within(card()).getByText('since Sep 21, 6:00 AM EDT')).toBeInTheDocument();
    expect(within(card()).queryByText(/stops/)).not.toBeInTheDocument();
    expect(within(card()).getByText('0 samples')).toBeInTheDocument();
    // A change takes a while to reach every process.
    expect(within(card()).getByText(/allow up to 30 seconds/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Turn off' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Turn on' })).not.toBeInTheDocument();
  });

  it('still names startups in a run that was turned on for them', async () => {
    live = control({
      status: 'on',
      run_active: true,
      run: controlRun({ operations: ['attempt.startup', 'terminal.open'] }),
    });
    render(<AdminMeasurementsPage />);
    expect(await within(card()).findByText('Sandbox startup, Terminal opening')).toBeVisible();
  });

  it('sends a null target when All servers is the choice', async () => {
    vi.mocked(startProfilingRun).mockImplementation(async () => {
      live = control({
        revision: 4,
        status: 'on',
        run_active: true,
        run: controlRun({ target: {}, operations: ['terminal.open'] }),
      });
      return accepted(live);
    });
    render(<AdminMeasurementsPage />);
    await openForm();

    chooseOption(server(), 'All servers');
    submit();

    await waitFor(() => expect(startProfilingRun).toHaveBeenCalledTimes(1));
    expect(vi.mocked(startProfilingRun).mock.calls[0][0].target).toEqual({ host: null });
    expect(await within(card()).findByText('All servers')).toBeInTheDocument();
  });

  it('refuses a submission with no server or no group instead of guessing one', async () => {
    render(<AdminMeasurementsPage />);
    await openForm();

    submit();
    await screen.findByText(/Choose a server, or All servers/);
    expect(startProfilingRun).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Terminal opening' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'File access' }));
    submit();
    await screen.findByText(/Choose at least one thing to measure/);
    expect(startProfilingRun).not.toHaveBeenCalled();
  });

  it('keeps the form and its values when an enable fails, and says why', async () => {
    vi.mocked(startProfilingRun).mockRejectedValue(
      new APIError('storage_unavailable', 'measurement storage is unavailable', 503),
    );
    render(<AdminMeasurementsPage />);
    await openForm();

    fireEvent.click(screen.getByRole('checkbox', { name: 'File access' }));
    chooseOption(server(), 'host-b');
    submit();

    await screen.findByText('measurement storage is unavailable');
    expect(screen.getByRole('checkbox', { name: 'File access' })).not.toBeChecked();
    expect(server()).toHaveTextContent('host-b');
    expect(screen.queryByLabelText('Duration')).not.toBeInTheDocument();
    expectReady(within(dialog()).getByRole('button', { name: 'Turn on' }));
    expect(within(card()).getByText('Off')).toBeInTheDocument();
  });

  it('retries an identical enable with the same request id instead of a second run', async () => {
    vi.mocked(startProfilingRun)
      .mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'offline'))
      .mockImplementationOnce(async () => {
        live = control({ revision: 4, status: 'on', run_active: true, run: controlRun() });
        return accepted(live);
      });
    render(<AdminMeasurementsPage />);
    await openForm();
    chooseOption(server(), 'host-a');
    submit();
    await screen.findByText(/Network error/);

    submit();
    await waitFor(() => expect(startProfilingRun).toHaveBeenCalledTimes(2));
    const [first, second] = vi.mocked(startProfilingRun).mock.calls;
    // A new id here would be a second run asked for by one admin click.
    expect(second[0]).toEqual(first[0]);
    expect(second[0].request_id).toBe(first[0].request_id);
  });

  it('stops the named run from its single Turn off button without a dialog, pending until it draws the answer', async () => {
    live = control({ status: 'on', run_active: true, run: controlRun() });
    let release: () => void = () => {};
    vi.mocked(stopProfilingRun).mockImplementation(async () => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      live = control({
        revision: 6,
        status: 'off',
        run: null,
        run_active: false,
        last_stopped_run: controlRun({
          stop_reason: 'stopped',
          stopped_at: '2026-09-21T10:03:00Z',
        }),
      });
      return accepted(live);
    });
    const confirm = vi.spyOn(window, 'confirm');
    try {
      render(<AdminMeasurementsPage />);
      const turnOff = await screen.findByRole('button', { name: 'Turn off' });
      expect(within(card()).getByText('On')).toBeInTheDocument();
      expect(switches()).toHaveLength(1);
      expect(within(card()).queryByRole('button', { name: 'Turn on' })).not.toBeInTheDocument();
      press(turnOff);

      await waitFor(() => expect(stopProfilingRun).toHaveBeenCalledTimes(1));
      expect(vi.mocked(stopProfilingRun).mock.calls[0][0]).toBe('prun-1');
      expect(vi.mocked(stopProfilingRun).mock.calls[0][1]).toEqual({
        request_id: expect.any(String),
      });
      expect(confirm).not.toHaveBeenCalled();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expectWaiting(screen.getByRole('button', { name: 'Turning off…' }), stopProfilingRun);
      await act(async () => {
        release();
      });

      expect(await within(card()).findByText('Off')).toBeInTheDocument();
      expect(within(card()).getByText('last run stopped Sep 21, 6:03 AM EDT')).toHaveAttribute(
        'title',
        'prun-1',
      );
      expect(screen.getByRole('button', { name: 'Turn on' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Turn off' })).not.toBeInTheDocument();
    } finally {
      confirm.mockRestore();
    }
  });

  it('counts the samples a live run has stored, from none', async () => {
    live = control({ status: 'on', run_active: true, run: controlRun(), stored_samples: 0 });
    render(<AdminMeasurementsPage />);
    const count = await within(card()).findByText('0 samples');
    expect(count).toHaveAttribute('title', expect.stringMatching(/one server-side record/));
    expect(within(card()).getByText('stops in 10:00')).toBeInTheDocument();

    live = control({ status: 'on', run_active: true, run: controlRun(), stored_samples: 7 });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await within(card()).findByText('7 samples');
  });

  it('clears the page for a revoked control read rather than showing a state', async () => {
    vi.mocked(getProfilingControl).mockRejectedValue(new APIError('INVALID_TOKEN', 'no', 403));
    render(<AdminMeasurementsPage />);
    await screen.findByText('Admin access required');
    expect(screen.queryByRole('heading', { name: 'Measurements' })).not.toBeInTheDocument();
    expect(screen.queryByText('Off')).not.toBeInTheDocument();
  });

  it('keeps the last successful read when a background poll fails, flagged as stale', async () => {
    vi.mocked(getProfilingControl).mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    render(<AdminMeasurementsPage />);
    // Nothing has been shown yet, so there is no state to keep.
    await screen.findByRole('alert');
    expect(within(card()).queryByRole('button', { name: 'Turn on' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await within(card()).findByText('Off');

    vi.mocked(getProfilingControl).mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await screen.findByText(/showing the last successful read/);
    expect(within(card()).getByText('Off')).toBeInTheDocument();
    expectReady(within(card()).getByRole('button', { name: 'Turn on' }));
  });

  it('says that the state could not be read until it can be, and keeps the button that has the focus', async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(getProfilingControl).mockRejectedValueOnce(
        new APIError('SERVER_ERROR', 'boom', 500),
      );
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      const again = within(card()).getByRole('button', { name: 'Try again' });
      again.focus();
      for (const press of [false, true]) {
        const answer = deferred<ProfilingControlSnapshot>();
        vi.mocked(getProfilingControl).mockClear().mockReturnValueOnce(answer.promise);
        if (press) fireEvent.click(again);
        await act(async () => {
          await vi.advanceTimersByTimeAsync(press ? 50 : 30_000);
        });
        expect(getProfilingControl).toHaveBeenCalledTimes(1);
        expect(within(card()).getByRole('alert')).toHaveTextContent(/^Could not read whether/);
        expect(again).toHaveFocus();
        await act(async () =>
          press ? answer.resolve(live) : answer.reject(new APIError('SERVER_ERROR', 'boom', 500)),
        );
      }
      expect(within(card()).queryByRole('alert')).not.toBeInTheDocument();
      expect(within(card()).getByText('Off')).toBeInTheDocument();
      expect(screen.getByRole('heading', { level: 1 })).toHaveFocus();
    } finally {
      vi.useRealTimers();
    }
  });

  it('re-reads a live run within five seconds and an idle one only at thirty', async () => {
    vi.useFakeTimers();
    try {
      live = control({ status: 'on', run_active: true, run: controlRun() });
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      const liveReads = vi.mocked(getProfilingControl).mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      expect(vi.mocked(getProfilingControl).mock.calls.length).toBeGreaterThan(liveReads);
    } finally {
      vi.useRealTimers();
    }
  });

  it('waits for a control read slower than its poll, and shows its answer', async () => {
    vi.useFakeTimers();
    try {
      live = control({ status: 'on', run_active: true, run: controlRun() });
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      const before = vi.mocked(getProfilingControl).mock.calls.length;
      const slow = deferred<ProfilingControlSnapshot>();
      vi.mocked(getProfilingControl).mockReturnValueOnce(slow.promise);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      expect(getProfilingControl).toHaveBeenCalledTimes(before + 1);
      expectReady(within(card()).getByRole('button', { name: 'Turn off' }));
      live = control();
      await act(async () => slow.resolve(live));
      expectReady(within(card()).getByRole('button', { name: 'Turn on' }));
    } finally {
      vi.useRealTimers();
    }
  });

  it('replaces a control read that has not answered within the limit', async () => {
    vi.useFakeTimers();
    try {
      live = control({ status: 'on', run_active: true, run: controlRun() });
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      vi.mocked(getProfilingControl).mockReturnValueOnce(
        deferred<ProfilingControlSnapshot>().promise,
      );
      live = control();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000 + STALLED_READ_MS);
      });
      expectReady(within(card()).getByRole('button', { name: 'Turn on' }));
    } finally {
      vi.useRealTimers();
    }
  });

  it('leaves an idle deployment alone until the thirty-second poll', async () => {
    vi.useFakeTimers();
    try {
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      const idleReads = vi.mocked(getProfilingControl).mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      // A five-second poll would have fired.
      expect(vi.mocked(getProfilingControl).mock.calls.length).toBe(idleReads);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(25000);
      });
      expect(vi.mocked(getProfilingControl).mock.calls.length).toBeGreaterThan(idleReads);
    } finally {
      vi.useRealTimers();
    }
  });

  it('reads nothing while the tab is hidden, and reads at once when it returns', async () => {
    const show = (hidden: boolean) => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
      document.dispatchEvent(new Event('visibilitychange'));
    };
    vi.useFakeTimers();
    try {
      live = control({ status: 'on', run_active: true, run: controlRun() });
      render(<AdminMeasurementsPage />);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(50);
      });
      await act(async () => show(true));
      vi.mocked(getProfilingControl).mockClear();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(getProfilingControl).not.toHaveBeenCalled();

      // Whatever is on screen was read before the tab was left.
      await act(async () => {
        show(false);
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(getProfilingControl).toHaveBeenCalledTimes(1);
    } finally {
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      vi.useRealTimers();
    }
  });
});
