// @vitest-environment jsdom
import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  archiveAdminSandbox,
  deleteAdminSandbox,
  getAdminSandbox,
  restoreAdminSandbox,
  restoreAdminSandboxCheckpoint,
  stopAdminSandbox,
  type AdminSandbox,
  type AdminSandboxDetail,
} from '@/lib/api/adminSandboxes';
import { answerConfirmations, sayNo, sayYesTwice } from '@/test/dialogs';
import { expectReady } from '@/test/heldRequest';
import { fakePollTimers } from '@/test/pollTimers';

vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  restoreAdminSandboxCheckpoint: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

import { SandboxManagement } from './SandboxManagement';

const observedAt = '2026-10-10T10:00:00Z';
const longAgo = '2026-10-01T00:00:00Z';

/** A running, idle sandbox with a current terminal report, shared by two sessions. */
function detail(overrides: Partial<AdminSandbox>): AdminSandboxDetail {
  return {
    observed_at: observedAt,
    sandbox: {
      ...SANDBOX_DEFAULTS,
      id: 'sandbox-one',
      origin_thread_id: 'thread-one',
      title: 'Fix login',
      user_id: 'owner-one',
      repo: 'org/repo',
      project_name: null,
      project_repositories: [],
      host: 'host-one',
      state: 'running',
      container_id: 'container-one',
      container_name: 'sandbox-one',
      generation: 4,
      runtime_id: 'codex',
      runtime_version: '1',
      execution_profile: 'trusted-v1',
      memory_limit: '4g',
      cpu_limit: '2',
      member_count: 2,
      active_attempt_count: 0,
      active_operation_count: 0,
      terminal_count: 0,
      terminal_count_observed_at: observedAt,
      created_at: observedAt,
      last_activity_at: observedAt,
      idle_deadline: null,
      updated_at: observedAt,
      host_last_heartbeat_at: observedAt,
      ...overrides,
    },
    members: [],
    deletion_attempts: [],
    latest_checkpoint: null,
    terminal_activity_error: null,
  };
}

interface Case {
  name: string;
  sandbox: Partial<AdminSandbox>;
  /** The button the administrator presses. */
  button: string;
  /** The whole text `confirm` shows; null when the action asks nothing. */
  confirmation: string | null;
}

const STOP_TAIL =
  'Its workspace files are kept. New work is blocked until the host confirms the stop.';
const FORCE_DISCARD_TAIL =
  'The server first verifies that its container is stopped or dead, and idle; it does not stop a running one. Workspace files and native session history on the host are destroyed and cannot be restored. Chat history remains.';
const DISCARD_TAIL =
  'Workspace files and native session history on the host are destroyed and cannot be restored. Chat history remains.';
const COLD_DISCARD_TAIL =
  'Only its checkpoint in S3 holds this sandbox, so it is deleted at once. The files saved in its checkpoint are lost to its chats, and the chats cannot continue. Their queued messages fail. Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.';
const STALE_REMOVAL_TAIL =
  'No container or file is deleted, and nothing is archived to S3. The entry returns when the host reports the sandbox running or new work resumes.';
const STOPPED_REMOVAL_TAIL =
  'Workspace files, native sessions and chat history are kept. The entry returns when one of its sessions resumes.';

const coldHostGone: Partial<AdminSandbox> = {
  state: 'cold',
  host_status: 'disabled',
  host_last_heartbeat_at: longAgo,
};
const stale: Partial<AdminSandbox> = { host_last_heartbeat_at: null };

const CASES: Case[] = [
  {
    name: 'stop',
    sandbox: {},
    button: 'Stop idle sandbox',
    confirmation: `Stop the idle sandbox shared by 2 sessions? ${STOP_TAIL}`,
  },
  {
    name: 'resume a deletion whose retries stopped',
    sandbox: { state: 'stopped', deletion_state: 'pending', deletion_retry_exhausted_at: longAgo },
    button: 'Resume deletion',
    confirmation:
      'Resume the existing deletion request for sandbox sandbox-one, shared by 2 sessions? It keeps its first choice to archive or not, and any archive already verified.',
  },
  {
    name: 'discard a sandbox still recorded as running',
    sandbox: {},
    button: 'Delete without archive',
    confirmation: `Permanently delete the sandbox shared by 2 sessions without uploading it to S3? ${FORCE_DISCARD_TAIL}`,
  },
  {
    name: 'discard a stopped sandbox',
    sandbox: { state: 'stopped' },
    button: 'Delete without archive',
    confirmation: `Permanently delete the stopped sandbox shared by 2 sessions without uploading it to S3? ${DISCARD_TAIL}`,
  },
  {
    name: 'discard a sandbox whose archive waits to be tried again',
    sandbox: { state: 'stopped', deletion_state: 'pending' },
    button: 'Delete without archive',
    confirmation: `Permanently delete the stopped sandbox shared by 2 sessions without uploading it to S3? ${DISCARD_TAIL}`,
  },
  {
    name: 'discard a sandbox whose archive ran out of retries',
    sandbox: { state: 'stopped', deletion_state: 'pending', deletion_retry_exhausted_at: longAgo },
    button: 'Delete without archive',
    confirmation: `Permanently delete the stopped sandbox shared by 2 sessions without uploading it to S3? ${DISCARD_TAIL}`,
  },
  {
    name: 'discard a cold sandbox whose host is gone',
    sandbox: coldHostGone,
    button: 'Delete without archive',
    confirmation: `Permanently delete sandbox sandbox-one, shared by 2 sessions? ${COLD_DISCARD_TAIL}`,
  },
  {
    name: 'restore a lost sandbox from its checkpoint',
    sandbox: { state: 'lost', container_id: null, restorable: true },
    button: 'Restore from checkpoint',
    confirmation:
      'The server first checks that S3 still has the checkpoint. The next message to one of its 2 sessions then restores the sandbox. Messages that already failed are not sent again.',
  },
  {
    name: 'remove a stale entry',
    sandbox: stale,
    button: 'Remove stale entry',
    confirmation: `Remove the stale sandbox entry shared by 2 sessions from the admin inventory? ${STALE_REMOVAL_TAIL}`,
  },
  {
    name: 'remove a stopped sandbox',
    sandbox: { state: 'stopped' },
    button: 'Remove from inventory',
    confirmation: `Remove the stopped sandbox shared by 2 sessions from the admin inventory? ${STOPPED_REMOVAL_TAIL}`,
  },
  {
    name: 'restore a removed sandbox',
    sandbox: { state: 'stopped', archived_at: observedAt },
    button: 'Restore to inventory',
    confirmation: null,
  },
];

let confirm: ReturnType<typeof answerConfirmations>;

beforeEach(() => {
  vi.resetAllMocks();
  confirm = answerConfirmations(false);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('what the administrator confirms before each sandbox action', () => {
  it.each(CASES)('$name', async ({ sandbox, button, confirmation }) => {
    vi.mocked(getAdminSandbox).mockResolvedValue(detail(sandbox));
    vi.mocked(restoreAdminSandbox).mockResolvedValue(detail(sandbox));
    render(
      <SandboxManagement
        sandboxId="sandbox-one"
        nowMs={performance.now()}
        onDenied={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    const control = await screen.findByRole('button', { name: button });
    expectReady(control);
    fireEvent.click(control);
    if (button === 'Delete without archive') {
      // The files are lost for good: the phrase typed out comes first, and
      // the red button then asks the confirmation as before.
      expect(confirm).not.toHaveBeenCalled();
      fireEvent.change(screen.getByLabelText('Type the phrase below to confirm'), {
        target: { value: 'delete 1 sandbox' },
      });
      fireEvent.click(
        screen.getByRole('button', { name: 'Permanently delete 1 sandbox owned by owner-one' }),
      );
    }

    await act(async () => {});
    if (confirmation === null) {
      await waitFor(() => expect(restoreAdminSandbox).toHaveBeenCalledOnce());
      expect(confirm).not.toHaveBeenCalled();
      return;
    }
    expect(confirm.mock.calls).toEqual([[confirmation]]);
    // A declined confirmation sends nothing.
    expect(stopAdminSandbox).not.toHaveBeenCalled();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
    expect(archiveAdminSandbox).not.toHaveBeenCalled();
    expect(restoreAdminSandbox).not.toHaveBeenCalled();
    expect(restoreAdminSandboxCheckpoint).not.toHaveBeenCalled();
  });

  it('restores a lost sandbox from its checkpoint after a yes', async () => {
    confirm.mockReturnValue(true);
    vi.mocked(getAdminSandbox).mockResolvedValue(
      detail({ state: 'lost', container_id: null, restorable: true }),
    );
    vi.mocked(restoreAdminSandboxCheckpoint).mockResolvedValue(
      detail({ state: 'cold', container_id: null, restorable: true }),
    );
    render(
      <SandboxManagement
        sandboxId="sandbox-one"
        nowMs={performance.now()}
        onDenied={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Restore from checkpoint' }));
    await waitFor(() => expect(restoreAdminSandboxCheckpoint).toHaveBeenCalledOnce());
    expect(vi.mocked(restoreAdminSandboxCheckpoint).mock.calls[0]?.[0]).toBe('sandbox-one');
    // It waits in its checkpoint now, so nothing is left to restore this way.
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Restore from checkpoint' })).toBeNull(),
    );
  });
});

describe('a yes and a no', () => {
  /** Asks to archive and delete a stopped sandbox, and leaves the question open. */
  async function ask() {
    confirm.stop();
    vi.mocked(getAdminSandbox).mockResolvedValue(detail({ state: 'stopped' }));
    vi.mocked(deleteAdminSandbox).mockResolvedValue(
      detail({ state: 'stopped', deletion_state: 'pending', deletion_requested_at: observedAt }),
    );
    render(
      <SandboxManagement
        sandboxId="sandbox-one"
        nowMs={performance.now()}
        onDenied={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Archive to S3 and delete' }));
    await screen.findByRole('dialog', { name: 'Archive and delete 1 sandbox' });
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  }

  it('sends nothing after a no', async () => {
    await ask();
    sayNo();
    await act(async () => {});
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it('sends one request after a yes', async () => {
    await ask();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
    sayYesTwice();
    await act(async () => {});
    expect(deleteAdminSandbox).toHaveBeenCalledOnce();
  });

  it('reads nothing while it asks, so the answer is about what was shown', async () => {
    fakePollTimers();
    try {
      await ask();
      const reads = vi.mocked(getAdminSandbox).mock.calls.length;
      await act(async () => vi.advanceTimersByTime(120_000));
      expect(getAdminSandbox).toHaveBeenCalledTimes(reads);
      sayNo();
      await act(async () => {});
      await act(async () => vi.advanceTimersByTime(120_000));
      expect(vi.mocked(getAdminSandbox).mock.calls.length).toBeGreaterThan(reads);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the phrase typed for Delete without archive', () => {
  const remove = { name: 'Permanently delete 1 sandbox owned by owner-one' };

  /** Opens the panel on a stopped sandbox and types its phrase; returns the panel. */
  async function typePhrase() {
    vi.mocked(getAdminSandbox).mockResolvedValue(detail({ state: 'stopped' }));
    render(
      <SandboxManagement
        sandboxId="sandbox-one"
        nowMs={performance.now()}
        onDenied={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Delete without archive' }));
    const panel = screen.getByRole('group', { name: 'Delete without archive' });
    fireEvent.change(within(panel).getByLabelText('Type the phrase below to confirm'), {
      target: { value: 'delete 1 sandbox' },
    });
    return panel;
  }

  /** The panel is still open with the phrase typed, after any pending update. */
  async function expectPhraseKept() {
    await act(async () => {});
    const panel = screen.getByRole('group', { name: 'Delete without archive' });
    expect(within(panel).getByLabelText('Type the phrase below to confirm')).toHaveValue(
      'delete 1 sandbox',
    );
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  }

  it('stays typed when the confirmation is declined, and closes once sent', async () => {
    vi.mocked(deleteAdminSandbox).mockResolvedValue(
      detail({
        state: 'stopped',
        deletion_state: 'pending',
        deletion_discard: true,
        deletion_requested_at: observedAt,
      }),
    );
    const panel = await typePhrase();
    fireEvent.click(within(panel).getByRole('button', remove));
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    await expectPhraseKept();

    confirm.mockReturnValue(true);
    fireEvent.click(within(panel).getByRole('button', remove));
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    await waitFor(() =>
      expect(
        screen.queryByRole('group', { name: 'Delete without archive' }),
      ).not.toBeInTheDocument(),
    );
  });

  it('stays typed while details too old to act on are read again', async () => {
    const panel = await typePhrase();
    confirm.mockImplementation(() => {
      vi.spyOn(performance, 'now').mockReturnValue(performance.now() + 90_001);
      return true;
    });
    fireEvent.click(within(panel).getByRole('button', remove));
    await act(async () => {});
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Refresh details before changing this sandbox.',
    );
    await expectPhraseKept();
    // The fresh details enable the red button again, with the phrase still typed.
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(2));
    await waitFor(() => expectReady(within(panel).getByRole('button', remove)));
  });
});
