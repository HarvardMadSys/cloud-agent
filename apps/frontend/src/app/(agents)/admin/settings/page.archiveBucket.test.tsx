// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentRunnerHosts } from '@/lib/api/admin';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import {
  getSandboxArchiveSettings,
  updateSandboxArchiveSettings,
} from '@/lib/api/adminArchiveSettings';
import { APIError } from '@/lib/utils/errors';

import AdminSettingsPage from './page';
import { applicationSnapshot, sandboxArchiveSettings } from './settingsTestFixtures';

// The archive bucket is set once: the control plane refuses a change with a
// typed 409. The archive card says why beside the bucket, so the Sandbox tab,
// which says why any other save was refused, does not say it again.

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams('tab=sandbox'),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: 'admin-a',
        role: 'free',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  setAgentHostSettings: vi.fn(),
  setAgentRuntimeVersion: vi.fn(),
}));
vi.mock('@/lib/api/adminArchiveSettings', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(),
  updateSandboxArchiveSettings: vi.fn(),
}));
vi.mock('@/lib/api/adminRuntimeUpgrades', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminRuntimeUpgrades')>()),
  getRuntimeUpgrades: vi.fn(async () => ({ runtimes: [], registry_waiting_on: [] })),
}));

const read = vi.mocked(getSandboxArchiveSettings);
const write = vi.mocked(updateSandboxArchiveSettings);

const ARCHIVES = sandboxArchiveSettings({
  enabled: true,
  s3_uri: 's3://example-archives/cloud-agent/sandbox',
  checkpoints_enabled: true,
});
const REFUSAL =
  'The archive bucket cannot be changed: 1 checkpoint of a sandbox that may still be restored ' +
  'is stored in s3://example-archives/cloud-agent/sandbox and can be read back or deleted ' +
  'only in that bucket. Moving a deployment to another bucket is not supported.';
const LOCKED = new APIError('archive_bucket_locked', REFUSAL, 409);

/** Watch for the page's 30-second reads; what this returns runs them now. */
function watchReads() {
  const timers = vi.spyOn(globalThis, 'setInterval');
  return async function readAgain() {
    const reads = read.mock.calls.length;
    const polls = timers.mock.calls.filter(([, ms]) => ms === 30_000);
    await act(async () => polls.forEach(([run]) => (run as () => void)()));
    await waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(reads));
  };
}

/** Ask for another bucket, and wait until the page has its answer. */
async function saveBucket(bucket: string) {
  const field = await screen.findByLabelText('S3 bucket');
  fireEvent.change(field, { target: { value: bucket } });
  fireEvent.click(screen.getByRole('button', { name: 'Save archive settings' }));
  await waitFor(() => expect(field).toBeEnabled());
  return field;
}

beforeEach(() => {
  vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
  vi.mocked(getAgentRunnerHosts).mockResolvedValue({
    hosts: [],
    active_host: null,
    runtime_versions: {},
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-12-11T00:00:00Z',
    host_settings: {},
    host_setting_definitions: [],
  });
  read.mockReset().mockResolvedValue(ARCHIVES);
  write.mockReset();
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a refused archive bucket change', () => {
  it('is said once, beside the bucket, with the draft kept', async () => {
    write.mockRejectedValueOnce(LOCKED);
    render(<AdminSettingsPage />);

    const field = await saveBucket('other-archives');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(REFUSAL);
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(expect.stringContaining(REFUSAL));
    expect(field).toHaveValue('other-archives');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  it('goes when the next archive save starts, so a different failure is said alone', async () => {
    write.mockRejectedValueOnce(LOCKED);
    render(<AdminSettingsPage />);
    const field = await saveBucket('other-archives');
    await screen.findByText(REFUSAL);

    let answer!: (cause: unknown) => void;
    write.mockReturnValueOnce(new Promise((_, reject) => (answer = reject)));
    fireEvent.click(screen.getByRole('button', { name: 'Save archive settings' }));
    await waitFor(() => expect(field).toBeDisabled());
    expect(screen.queryByText(REFUSAL)).not.toBeInTheDocument();
    expect(field).toHaveAttribute('aria-invalid', 'false');

    await act(async () => answer(new APIError('UNKNOWN_ERROR', 'Service unavailable', 503)));
    await waitFor(() => expect(field).toBeEnabled());
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent('Service unavailable');
    expect(field).toHaveAttribute('aria-invalid', 'false');
  });

  it('stays through a read of the same revision, and goes at a new one', async () => {
    const readAgain = watchReads();
    write.mockRejectedValueOnce(LOCKED);
    render(<AdminSettingsPage />);
    const field = await saveBucket('other-archives');
    await screen.findByText(REFUSAL);

    await readAgain();
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSAL);

    // Another administrator saved meanwhile: the draft is stale, and the
    // refusal answered the revision before.
    read.mockResolvedValue({ ...ARCHIVES, max_archive_bytes: 1_073_741_824, revision: 2 });
    await readAgain();
    await waitFor(() => expect(screen.queryByText(REFUSAL)).not.toBeInTheDocument());
    expect(field).toHaveValue('other-archives');
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(screen.getByRole('alert')).toHaveTextContent(
      'These settings changed while you were editing.',
    );
  });

  it('leaves any other failure to the tab, which offers no Retry', async () => {
    write.mockRejectedValueOnce(
      new APIError(
        'UNKNOWN_ERROR',
        'Sandbox archive settings changed since this page loaded.',
        409,
      ),
    );
    render(<AdminSettingsPage />);

    const field = await saveBucket('other-archives');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Sandbox archive settings changed since this page loaded.',
    );
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });
});
