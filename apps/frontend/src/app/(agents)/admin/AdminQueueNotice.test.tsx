// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAdminQueueStatus, type AdminQueueStatus } from '@/lib/api/queueStatus';

import { AdminQueueNotice, queueNoticeText } from './AdminQueueNotice';

vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: vi.fn() }));

function status(
  alarm: string,
  queue: Record<string, number> = {},
  servers_to_update: string[] = [],
  removed_servers: string[] = [],
): AdminQueueStatus {
  return { alarm, queue, servers_to_update, removed_servers, checked_at: '2026-01-01T00:00:00Z' };
}
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('admin queue outage notice', () => {
  it('names the empty credential, the value to save and where', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValue(
      status('execution_unconfigured', {
        control_signing_key_missing: 1,
        control_signing_key_in_environment: 1,
      }),
    );
    render(<AdminQueueNotice />);
    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent('Turns are not starting.');
    expect(notice).toHaveTextContent('AGENT_CONTROL_TOKEN_SECRET');
    expect(screen.getByRole('link', { name: 'Open Settings' })).toHaveAttribute(
      'href',
      '/admin/settings/security',
    );
  });

  it.each([
    [{ control_signing_key_missing: 1 }, 'the server signing key is empty', false],
    [
      { control_signing_key_missing: 1, control_signing_key_in_environment: 1 },
      'the server signing key is empty',
      true,
    ],
  ])('names the empty signing key (%o)', (queue, text, inEnvironment) => {
    const notice = queueNoticeText(status('execution_unconfigured', queue));
    expect(notice?.text).toContain(text);
    expect(notice?.text.includes('AGENT_CONTROL_TOKEN_SECRET')).toBe(inEnvironment);
    expect(notice?.href).toBe('/admin/settings/security');
  });

  it('shows nothing while turns start or when the read fails', async () => {
    vi.mocked(getAdminQueueStatus).mockResolvedValueOnce(status(''));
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
    [
      'queued_for_removed_host',
      { queued: 0, unavailable: 0, host_removed: 1, running: 2 },
      '1 turn waiting for a task’s server that was removed',
    ],
    ['queue_health_unavailable', {}, 'could not be read'],
  ])('says what %s means and links Servers', (alarm, queue, text) => {
    const notice = queueNoticeText(status(alarm, queue));
    expect(notice?.text).toContain(text);
    expect(notice?.href).toBe('/admin/servers');
  });

  it('names the servers that turns wait for until their update', () => {
    const notice = queueNoticeText(
      status('queued_for_server_update', { queued: 4, update_outstanding: 3, running: 2 }, [
        'runner-a',
        'runner-b',
      ]),
    );
    expect(notice?.text).toBe(
      '3 turns waiting past the alert age for runner-a, runner-b. No turn starts there until the server is updated.',
    );
    expect(notice?.href).toBe('/admin/servers');
  });

  it('names the removed servers that turns wait for', () => {
    const waiting = { queued: 0, host_removed: 3, running: 2 };
    const text = (names: string[]) =>
      queueNoticeText(status('queued_for_removed_host', waiting, [], names))?.text;
    expect(text(['runner-a', 'runner-b'])).toContain(
      '3 turns waiting for a task’s server that was removed: runner-a, runner-b. Such a turn',
    );
    // Their names could not be read.
    expect(text([])).toContain('server that was removed. Such a turn');
  });

  it.each([
    status('queued_for_server_update', { queued: 1, update_outstanding: 1 }, ['runner-a']),
    status('queued_for_removed_host', { queued: 0, host_removed: 1 }),
  ])('does not say that all turns wait while other servers run them', async (answer) => {
    vi.mocked(getAdminQueueStatus).mockResolvedValue(answer);
    render(<AdminQueueNotice />);
    expect(await screen.findByText('Some turns are not starting.')).toBeVisible();
  });

  it('says how many turns wait for a reason that it does not know', () => {
    const notice = queueNoticeText(status('a_later_alarm', { queued: 2 }));
    expect(notice?.text).toBe('2 turns waiting past the alert age.');
  });

  it('says that restores keep failing and links Sandboxes', () => {
    const notice = queueNoticeText(
      status('sandbox_restore_failing', {
        queued: 0,
        unavailable: 0,
        restore_failing: 1,
        running: 2,
      }),
    );
    expect(notice?.text).toContain('failing to restore 1 sandbox that a message waits for');
    expect(notice?.href).toBe('/admin/sandboxes');
  });
});
