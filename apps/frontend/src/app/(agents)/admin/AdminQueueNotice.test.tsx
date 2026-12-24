// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAdminQueueStatus } from '@/lib/api/queueStatus';

import { AdminQueueNotice, queueNoticeText } from './AdminQueueNotice';

vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('admin queue outage notice', () => {
  it('names the empty credential, the value to save and where', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValue({
      alarm: 'execution_unconfigured',
      queue: {
        sandbox_manager_credential_missing: 1,
        sandbox_manager_credential_in_environment: 1,
      },
    });
    render(<AdminQueueNotice />);
    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent('Turns are not starting.');
    expect(notice).toHaveTextContent('AGENT_SANDBOX_MANAGER_TOKEN');
    expect(screen.getByRole('link', { name: 'Open Settings' })).toHaveAttribute(
      'href',
      '/admin/settings',
    );
  });

  it.each([
    [{ control_signing_key_missing: 1 }, 'the host and worker signing key is empty', false],
    [
      { control_signing_key_missing: 1, control_signing_key_in_environment: 1 },
      'the host and worker signing key is empty',
      true,
    ],
    [
      { control_signing_key_missing: 1, sandbox_manager_credential_missing: 1 },
      'the sandbox manager credential and the host and worker signing key are empty',
      false,
    ],
  ])('names the empty signing key (%o)', (queue, text, inEnvironment) => {
    const notice = queueNoticeText({ alarm: 'execution_unconfigured', queue });
    expect(notice?.text).toContain(text);
    expect(notice?.text.includes('AGENT_CONTROL_TOKEN_SECRET')).toBe(inEnvironment);
    expect(notice?.href).toBe('/admin/settings');
  });

  it('shows nothing while turns start or when the read fails', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValueOnce({ alarm: '', queue: {} });
    render(<AdminQueueNotice />);
    await waitFor(() => expect(getAdminQueueStatus).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    cleanup();
    clearAccountResources();
    vi.mocked(getAdminQueueStatus).mockRejectedValueOnce(new Error('403'));
    render(<AdminQueueNotice />);
    await waitFor(() => expect(getAdminQueueStatus).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    [
      'queued_without_host',
      { queued: 3, unavailable: 2, running: 0 },
      '3 turns waiting past the alert age; 2 turns of them have no online server',
    ],
    ['queue_not_starting', { queued: 1, unavailable: 0, running: 0 }, '1 turn waiting'],
    [
      'queued_without_storage',
      { queued: 3, unavailable: 0, storage_low: 2, running: 1 },
      '2 turns waiting for a new sandbox',
    ],
    ['queue_health_unavailable', {}, 'could not be read'],
  ])('says what %s means and links Servers', (alarm, queue, text) => {
    const notice = queueNoticeText({ alarm, queue });
    expect(notice?.text).toContain(text);
    expect(notice?.href).toBe('/admin/hosts');
  });

  it('says that restores keep failing and links Sandboxes', () => {
    const notice = queueNoticeText({
      alarm: 'sandbox_restore_failing',
      queue: { queued: 0, unavailable: 0, restore_failing: 1, running: 2 },
    });
    expect(notice?.text).toContain('failing to restore 1 sandbox that a message waits for');
    expect(notice?.href).toBe('/admin/sandboxes');
  });
});
