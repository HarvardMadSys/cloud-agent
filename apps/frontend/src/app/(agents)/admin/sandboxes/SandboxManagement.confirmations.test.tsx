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
  stopAdminSandbox,
  type AdminSandbox,
  type AdminSandboxDetail,
} from '@/lib/api/adminSandboxes';
import { answerConfirmations, REFUSALS, sayYesTwice } from '@/test/dialogs';

vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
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
  'This stops the container for every member and retains its workspace files. New work is blocked until the host confirms the stop.';
const FORCE_DELETE_TAIL =
  'The server refuses if that exact container is still running or has activity; this action does not stop a running container. Workspace files and native session history are still uploaded to S3 and verified before deletion. Live native resume will no longer be available. Chat history remains.';
const ARCHIVE_DELETE_TAIL =
  'Workspace files and native session history will be uploaded to S3 and verified before the retained container is deleted for every member. Live native resume will no longer be available. Chat history remains.';
const FORCE_DISCARD_TAIL =
  'The server refuses if that exact container is still running or has activity; this action does not stop a running container. Workspace files and native session history on the host will be destroyed and will not be uploaded. Live native resume will no longer be available. Chat history remains.';
const DISCARD_TAIL =
  'Workspace files and native session history on the host will be destroyed and cannot be restored. Live native resume will no longer be available. Chat history remains.';
const COLD_DISCARD_TAIL =
  'Only its checkpoint in S3 holds this sandbox and its host is gone, so it is deleted at once and no host is asked. Its chats’ queued messages fail, and live native resume will no longer be available. Chat history remains. The checkpoint stays in S3 under the bucket’s lifecycle rules.';
const STALE_REMOVAL_TAIL =
  'This removes only the inventory entry. It does not delete any retained container or files and creates no S3 archive. Chat history and recorded native state are retained. If the host reports the sandbox running or new work resumes, the entry returns to the inventory. You can also restore it using Include removed.';
const STOPPED_REMOVAL_TAIL =
  'Workspace files, native sessions, and chat history are retained. Resuming a session returns the sandbox to the inventory. You can also restore it using Include removed.';

const coldHostGone: Partial<AdminSandbox> = {
  state: 'cold',
  host_status: 'disabled',
  host_last_heartbeat_at: longAgo,
};
const stale: Partial<AdminSandbox> = { host_last_heartbeat_at: null };
const deleted: Partial<AdminSandbox> = {
  state: 'lost',
  container_id: null,
  deletion_state: 'deleted',
};

const CASES: Case[] = [
  {
    name: 'stop',
    sandbox: {},
    button: 'Stop idle sandbox',
    confirmation: `Stop the idle sandbox shared by 2 sessions? ${STOP_TAIL}`,
  },
  {
    name: 'stop, one session',
    sandbox: { member_count: 1 },
    button: 'Stop idle sandbox',
    confirmation: `Stop the idle sandbox shared by 1 session? ${STOP_TAIL}`,
  },
  {
    name: 'resume a deletion whose retries stopped',
    sandbox: { state: 'stopped', deletion_state: 'pending', deletion_retry_exhausted_at: longAgo },
    button: 'Resume deletion',
    confirmation:
      'Resume the existing deletion request for sandbox sandbox-one, shared by 2 sessions? Its original archive/discard choice and any verified archive receipt will be retained.',
  },
  {
    name: 'resume a deletion, one session',
    sandbox: {
      state: 'running',
      member_count: 1,
      deletion_state: 'archived',
      deletion_retry_exhausted_at: longAgo,
    },
    button: 'Resume deletion',
    confirmation:
      'Resume the existing deletion request for sandbox sandbox-one, shared by 1 session? Its original archive/discard choice and any verified archive receipt will be retained.',
  },
  {
    name: 'force delete a sandbox still recorded as running',
    sandbox: {},
    button: 'Verify stopped and force delete',
    confirmation: `Verify the exact retained container shared by 2 sessions is stopped or dead, and idle, then permanently delete it? ${FORCE_DELETE_TAIL}`,
  },
  {
    name: 'archive and delete a stopped sandbox',
    sandbox: { state: 'stopped' },
    button: 'Archive to S3 and delete',
    confirmation: `Archive to S3 and permanently delete the stopped sandbox shared by 2 sessions? ${ARCHIVE_DELETE_TAIL}`,
  },
  {
    name: 'archive and delete, one session',
    sandbox: { state: 'stopped', member_count: 1 },
    button: 'Archive to S3 and delete',
    confirmation: `Archive to S3 and permanently delete the stopped sandbox shared by 1 session? ${ARCHIVE_DELETE_TAIL}`,
  },
  {
    name: 'discard a sandbox still recorded as running',
    sandbox: {},
    button: 'Delete without archive',
    confirmation: `Verify the exact retained container shared by 2 sessions is stopped or dead, and idle, then delete it without an S3 archive? ${FORCE_DISCARD_TAIL}`,
  },
  {
    name: 'discard a stopped sandbox',
    sandbox: { state: 'stopped' },
    button: 'Delete without archive',
    confirmation: `Permanently delete the stopped sandbox shared by 2 sessions without uploading it to S3? ${DISCARD_TAIL}`,
  },
  {
    name: 'discard a stopped sandbox, one session',
    sandbox: { state: 'stopped', member_count: 1 },
    button: 'Delete without archive',
    confirmation: `Permanently delete the stopped sandbox shared by 1 session without uploading it to S3? ${DISCARD_TAIL}`,
  },
  {
    name: 'discard a cold sandbox whose host is gone',
    sandbox: coldHostGone,
    button: 'Delete without archive',
    confirmation: `Permanently delete sandbox sandbox-one, shared by 2 sessions? ${COLD_DISCARD_TAIL}`,
  },
  {
    name: 'discard a cold sandbox, one session',
    sandbox: { ...coldHostGone, member_count: 1 },
    button: 'Delete without archive',
    confirmation: `Permanently delete sandbox sandbox-one, shared by 1 session? ${COLD_DISCARD_TAIL}`,
  },
  {
    name: 'remove a deleted sandbox that was archived',
    sandbox: deleted,
    button: 'Remove from inventory',
    confirmation:
      'Remove this deleted sandbox from the admin inventory? Its S3 archive and chat history remain available. You can restore its inventory entry using Include removed.',
  },
  {
    name: 'remove a deleted sandbox that was discarded',
    sandbox: { ...deleted, deletion_discard: true },
    button: 'Remove from inventory',
    confirmation:
      'Remove this deleted sandbox from the admin inventory? Chat history remains available. It was deleted without an S3 archive. You can restore its inventory entry using Include removed.',
  },
  {
    name: 'remove a stale entry',
    sandbox: stale,
    button: 'Remove stale entry',
    confirmation: `Remove the stale sandbox entry shared by 2 sessions from the admin inventory? ${STALE_REMOVAL_TAIL}`,
  },
  {
    name: 'remove a stale entry, one session',
    sandbox: { ...stale, member_count: 1 },
    button: 'Remove stale entry',
    confirmation: `Remove the stale sandbox entry shared by 1 session from the admin inventory? ${STALE_REMOVAL_TAIL}`,
  },
  {
    name: 'remove a stopped sandbox',
    sandbox: { state: 'stopped' },
    button: 'Remove from inventory',
    confirmation: `Remove the stopped sandbox shared by 2 sessions from the admin inventory? ${STOPPED_REMOVAL_TAIL}`,
  },
  {
    name: 'remove a stopped sandbox, one session',
    sandbox: { state: 'stopped', member_count: 1 },
    button: 'Remove from inventory',
    confirmation: `Remove the stopped sandbox shared by 1 session from the admin inventory? ${STOPPED_REMOVAL_TAIL}`,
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
    expect(control).toBeEnabled();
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

  it.each(REFUSALS)('sends nothing after %s', async (_name, refuse) => {
    await ask();
    refuse();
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
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setInterval', 'clearInterval'] });
    try {
      await ask();
      const reads = vi.mocked(getAdminSandbox).mock.calls.length;
      await act(async () => vi.advanceTimersByTime(120_000));
      expect(getAdminSandbox).toHaveBeenCalledTimes(reads);
      REFUSALS[0][1]();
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
    await waitFor(() => expect(within(panel).getByRole('button', remove)).toBeEnabled());
  });
});
