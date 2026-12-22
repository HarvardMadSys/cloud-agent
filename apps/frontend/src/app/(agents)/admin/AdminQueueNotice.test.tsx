// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getAdminQueueStatus } from '@/lib/api/queueStatus';

import { AdminQueueNotice, queueNoticeText } from './AdminQueueNotice';

vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const AT = '2026-12-21T19:00:00Z';

describe('admin queue outage notice', () => {
  it('names the empty credential, the value to save and where', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValue({
      alarm: 'execution_unconfigured',
      queue: {
        sandbox_manager_credential_missing: 1,
        sandbox_manager_credential_in_environment: 1,
      },
      checked_at: AT,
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
    const notice = queueNoticeText({ alarm: 'execution_unconfigured', queue, checked_at: AT });
    expect(notice?.text).toContain(text);
    expect(notice?.text.includes('AGENT_CONTROL_TOKEN_SECRET')).toBe(inEnvironment);
    expect(notice?.href).toBe('/admin/settings');
  });

  it('shows nothing while turns start or when the read fails', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValueOnce({ alarm: '', queue: {}, checked_at: AT });
    render(<AdminQueueNotice />);
    await waitFor(() => expect(getAdminQueueStatus).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    cleanup();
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
    ['queue_health_unavailable', {}, 'could not be read'],
  ])('says what %s means and links Servers', (alarm, queue, text) => {
    const notice = queueNoticeText({ alarm, queue, checked_at: AT });
    expect(notice?.text).toContain(text);
    expect(notice?.href).toBe('/admin/hosts');
  });
});
