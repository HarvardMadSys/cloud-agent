// @vitest-environment jsdom
import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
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

import {
  deleteAdminSandbox,
  getAdminSandboxHistory,
  type AdminSandbox,
  type AdminSandboxDetail,
  type AdminSandboxHistory,
  type AdminSandboxHistoryEvent,
} from '@/lib/api/adminSandboxes';
import type { AgentAccessApi } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { inTimeZone } from '@/test/timeZone';
import { answerConfirmations, sayNo, sayYesTwice } from '@/test/dialogs';

const auth = vi.hoisted(() => ({
  id: 'admin-one',
  access: undefined as AgentAccessApi | undefined,
}));
const navigation = vi.hoisted(() => ({
  sandboxId: 'sandbox/one',
}));

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: auth.id, agent_access: auth.access } } }),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ sandboxId: navigation.sandboxId }),
}));
vi.mock('@/lib/api/adminSandboxes', () => ({
  deleteAdminSandbox: vi.fn(),
  getAdminSandboxHistory: vi.fn(),
}));

import { deferred } from '@/test/deferred';
import { fakePollTimers } from '@/test/pollTimers';
import { setPageHidden } from '@/test/pageVisibility';
import { ADMIN_UNANSWERED_CHANGE_MS } from '../../adminReads';
import { changeUnderWay } from '../../changeUnderWay';
import AdminSandboxHistoryPage from './page';

const observedAt = '2026-10-10T10:00:00Z';

function sandbox(overrides: Partial<AdminSandbox> = {}): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id: 'sandbox/one',
    origin_thread_id: 'thread/one',
    title: 'Fix login',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    user_id: 'owner-one',
    host: 'host-one',
    container_id: 'container-one',
    container_name: 'agent-sandbox-one',
    runtime_id: 'codex',
    runtime_version: '1.2.3',
    execution_profile: 'trusted-v1',
    state: 'stopped',
    generation: 4,
    stop_requested_at: observedAt,
    archived_at: null,
    deletion_state: 'none',
    deletion_requested_at: null,
    deletion_request_id: null,
    deletion_archive_key: null,
    deletion_sha256: null,
    deletion_size_bytes: null,
    deleted_at: null,
    deletion_error: null,
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 1,
    active_attempt_count: 0,
    active_operation_count: 0,
    created_at: '2026-10-10T09:00:00Z',
    last_activity_at: '2026-10-10T09:59:00Z',
    idle_deadline: null,
    updated_at: observedAt,
    host_last_heartbeat_at: observedAt,
    ...overrides,
  };
}

function event(
  id: number,
  eventType: string,
  createdAt: string,
  overrides: Partial<AdminSandboxHistoryEvent> = {},
): AdminSandboxHistoryEvent {
  return {
    id,
    generation: 4,
    event_type: eventType,
    from_state: null,
    to_state: null,
    source: 'system',
    actor_id: null,
    created_at: createdAt,
    details: {},
    ...overrides,
  };
}

function history(overrides: Partial<AdminSandboxHistory> = {}): AdminSandboxHistory {
  return {
    sandbox: sandbox(),
    members: [
      {
        thread_id: 'thread/one',
        title: 'Main session',
        user_id: 'owner-one',
        resident_slot_id: 0,
        resident_state: 'stopped',
        context_status: 'ready',
        native_state: 'ready',
        active_attempt_id: null,
        last_settled_job_id: 'job-one',
        created_at: '2026-10-10T09:00:00Z',
        updated_at: observedAt,
      },
    ],
    member_history_count: 1,
    member_history_truncated: false,
    latest_checkpoint: null,
    events: [
      event(2, 'sandbox.stopped', '2026-10-10T09:02:00Z', {
        from_state: 'running',
        to_state: 'stopped',
        source: 'host',
      }),
      event(1, 'sandbox.created', '2026-10-10T09:00:00Z', {
        to_state: 'provisioning',
        details: { image_digest: 'sha256:abc' },
      }),
    ],
    observed_at: observedAt,
    next_cursor: null,
    ...overrides,
  };
}

function pendingDetail(): AdminSandboxDetail {
  return {
    sandbox: sandbox({
      deletion_state: 'pending',
      deletion_requested_at: '2026-10-10T10:01:00Z',
    }),
    members: history().members,
    observed_at: '2026-10-10T10:01:00Z',
    deletion_attempts: [],
    latest_checkpoint: null,
    terminal_activity_error: null,
  };
}

let confirm: ReturnType<typeof answerConfirmations>;

beforeEach(() => {
  vi.resetAllMocks();
  auth.id = 'admin-one';
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  navigation.sandboxId = 'sandbox/one';
  vi.mocked(getAdminSandboxHistory).mockResolvedValue(history());
  vi.mocked(deleteAdminSandbox).mockResolvedValue(pendingDetail());
  confirm = answerConfirmations();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

// The page says local times, with the zone named; these tests view it from New York.
inTimeZone('America/New_York');

/** The note that the sandbox is deleted, and when. */
function deletedNote(_: string, element: Element | null): boolean {
  return (
    element?.getAttribute('role') === 'status' &&
    /^Sandbox deleted\b.* Deleted Oct 10, 2026, 6:02:00\sAM EDT\.$/.test(element.textContent ?? '')
  );
}

/**
 * Delete without archive: the phrase typed out enables the red button, which
 * then asks the confirmation.
 */
function deleteWithoutArchive(control: HTMLElement) {
  fireEvent.click(control);
  fireEvent.change(screen.getByLabelText('Type the phrase below to confirm'), {
    target: { value: 'delete 1 sandbox' },
  });
  fireEvent.click(
    screen.getByRole('button', { name: 'Permanently delete 1 sandbox owned by owner-one' }),
  );
}

describe('admin sandbox history', () => {
  it('renders lifecycle events chronologically with states, sources, timestamps, and details, and the bounded member history', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        member_history_count: 300,
        member_history_truncated: true,
      }),
    );
    render(<AdminSandboxHistoryPage />);

    expect(await screen.findByRole('heading', { name: 'Fix login' })).toBeInTheDocument();
    expect(getAdminSandboxHistory).toHaveBeenCalledWith(
      'sandbox/one',
      { limit: 200 },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('link', { name: 'Main session' })).toHaveAttribute(
      'href',
      '/admin/sessions/thread%2Fone',
    );
    expect(screen.getByRole('heading', { name: 'Member sessions (300)' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Showing 1 of 300 historical member sessions',
    );

    const list = screen.getByRole('list', { name: 'Sandbox history' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Sandbox created');
    expect(rows[0]).toHaveTextContent('unknown → provisioning');
    expect(rows[0]).toHaveTextContent('Source: system');
    expect(rows[0]).toHaveTextContent('Image digest');
    expect(rows[0]).toHaveTextContent('sha256:abc');
    expect(rows[1]).toHaveTextContent('Sandbox stopped');
    expect(rows[1]).toHaveTextContent('running → stopped');
    expect(rows[1]).toHaveTextContent('Source: host');
    expect(rows[0].querySelector('time')).toHaveTextContent('Oct 10, 2026, 5:00:00 AM EDT');
    expect(rows[0].querySelector('time')).toHaveAttribute(
      'title',
      expect.stringMatching(/\nOct 10, 2026, 9:00:00\sAM UTC$/),
    );
  });

  it('is found by a link to the section that names its former id', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(history());
    render(<AdminSandboxHistoryPage />);

    const section = await screen.findByRole('region', { name: 'History' });
    expect(within(section).getByRole('list', { name: 'Sandbox history' })).toBeInTheDocument();
    expect(document.getElementById('sandbox-history-heading')).toHaveTextContent('History');
    expect(document.getElementById('sandbox-trajectory-heading')).toBe(section);
  });

  it('prints when the sandbox was created and last active in local time and in UTC, with no hover needed', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(history());
    render(<AdminSandboxHistoryPage />);

    const created = (await screen.findByText('Created', { selector: 'dt' })).nextElementSibling;
    expect(created).toHaveTextContent('Oct 10, 2026, 5:00:00 AM EDT');
    expect(created).toHaveTextContent('Oct 10, 2026, 9:00:00 AM UTC');
    const active = screen.getByText('Last activity', { selector: 'dt' }).nextElementSibling;
    expect(active).toHaveTextContent('Oct 10, 2026, 5:59:00 AM EDT');
    expect(active).toHaveTextContent('Oct 10, 2026, 9:59:00 AM UTC');
  });

  it('shows the latest restorable checkpoint, or none', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        latest_checkpoint: {
          id: 'c'.repeat(32),
          generation: 1,
          host: 'runner-one',
          size_bytes: 12 * 1024 * 1024,
          new_layer_bytes: 12 * 1024 * 1024,
          state: 'reported',
          captured_at: '2026-10-10T09:05:00Z',
          recorded_at: '2026-10-10T09:05:10Z',
          durations_ms: {},
        },
      }),
    );
    render(<AdminSandboxHistoryPage />);

    const label = await screen.findByText('Latest checkpoint');
    expect(label.nextElementSibling).toHaveTextContent('12 MiB');
    expect(label.nextElementSibling).toHaveTextContent('Oct 10, 2026, 5:05:00 AM EDT');
    expect(label.nextElementSibling).toHaveTextContent('Oct 10, 2026, 9:05:00 AM UTC');
    cleanup();

    vi.mocked(getAdminSandboxHistory).mockResolvedValue(history());
    render(<AdminSandboxHistoryPage />);
    expect((await screen.findByText('Latest checkpoint')).nextElementSibling).toHaveTextContent(
      'None',
    );
  });

  it('renders a deleted tombstone and its final lifecycle event on direct access', async () => {
    // The receipt's numbers are English, as the page is, whatever the browser's language.
    setBrowserNumberLocale('de-DE');
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        sandbox: sandbox({
          state: 'lost',
          container_id: null,
          deletion_state: 'deleted',
          deletion_requested_at: '2026-10-10T10:01:00Z',
          deletion_archive_key: 's3://sandbox-archives/sandbox-one.tar.gz',
          deletion_sha256: 'a'.repeat(64),
          deletion_size_bytes: 12_345,
          deleted_at: '2026-10-10T10:02:00Z',
        }),
        events: [
          event(3, 'deleted', '2026-10-10T10:02:00Z', {
            from_state: 'stopped',
            to_state: 'deleted',
            source: 'host',
          }),
        ],
      }),
    );
    render(<AdminSandboxHistoryPage />);

    expect(await screen.findByText(deletedNote)).toBeInTheDocument();
    expect(screen.getByText('s3://sandbox-archives/sandbox-one.tar.gz')).toHaveProperty(
      'tagName',
      'CODE',
    );
    expect(screen.getByText(/Archive size: 12,345 bytes/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sandbox deleted' })).toBeDisabled();
    const timeline = screen.getByRole('list', { name: 'Sandbox history' });
    expect(within(timeline).getByText('Deleted')).toBeInTheDocument();
  });
  it('loads and merges another history page without duplicating events', async () => {
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(history({ next_cursor: 'next+page' }))
      .mockResolvedValueOnce(
        history({
          events: [
            event(1, 'sandbox.created', '2026-10-10T09:00:00Z'),
            event(3, 'sandbox.started', '2026-10-10T09:01:00Z', {
              from_state: 'starting',
              to_state: 'running',
            }),
          ],
          next_cursor: null,
        }),
      );
    render(<AdminSandboxHistoryPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Show more events' }));
    await waitFor(() => expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2));
    expect(getAdminSandboxHistory).toHaveBeenLastCalledWith(
      'sandbox/one',
      { limit: 200, cursor: 'next+page' },
      expect.any(AbortSignal),
    );

    const rows = within(screen.getByRole('list', { name: 'Sandbox history' })).getAllByRole(
      'listitem',
    );
    expect(rows).toHaveLength(3);
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining('Sandbox created'),
      expect.stringContaining('Sandbox started'),
      expect.stringContaining('Sandbox stopped'),
    ]);
    expect(screen.queryByRole('button', { name: 'Show more events' })).not.toBeInTheDocument();
  });

  it('does not let stale pagination overwrite a newer deletion tombstone', async () => {
    fakePollTimers();
    let resolveOlder!: (value: AdminSandboxHistory) => void;
    const olderPage = new Promise<AdminSandboxHistory>((resolve) => {
      resolveOlder = resolve;
    });
    const pending = history({
      sandbox: sandbox({
        deletion_state: 'pending',
        deletion_requested_at: '2026-10-10T10:01:00Z',
      }),
      next_cursor: 'older-events',
    });
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(pending)
      .mockReturnValueOnce(olderPage)
      .mockResolvedValueOnce(
        history({
          sandbox: sandbox({
            state: 'lost',
            container_id: null,
            deletion_state: 'deleted',
            deletion_requested_at: '2026-10-10T10:01:00Z',
            deletion_archive_key: 's3://sandbox-archives/sandbox-one.tar.gz',
            deleted_at: '2026-10-10T10:02:00Z',
          }),
          events: [
            event(3, 'deleted', '2026-10-10T10:02:00Z', {
              from_state: 'stopped',
              to_state: 'deleted',
              source: 'host',
            }),
          ],
        }),
      );
    render(<AdminSandboxHistoryPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Show more events' }));
    await waitFor(() => expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2));
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    expect(await screen.findByText(deletedNote)).toBeInTheDocument();

    await act(async () => {
      resolveOlder(
        history({
          sandbox: pending.sandbox,
          events: [event(1, 'sandbox.created', '2026-10-10T09:00:00Z')],
          next_cursor: null,
          observed_at: '2026-10-10T10:01:30Z',
        }),
      );
      await olderPage;
    });

    expect(screen.getByText(deletedNote)).toBeInTheDocument();
    expect(screen.queryByText(/Archiving to S3/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sandbox deleted' })).toBeDisabled();
  });

  it('deletes only a stopped sandbox and retains the completed history', async () => {
    fakePollTimers();
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(history())
      .mockResolvedValueOnce(
        history({
          sandbox: sandbox({
            state: 'lost',
            container_id: null,
            deletion_state: 'deleted',
            deletion_requested_at: '2026-10-10T10:01:00Z',
            deletion_archive_key: 's3://sandbox-archives/sandbox-one.tar.gz',
            deletion_sha256: 'b'.repeat(64),
            deletion_size_bytes: 4_096,
            deleted_at: '2026-10-10T10:02:00Z',
          }),
          events: [
            event(3, 'deleted', '2026-10-10T10:02:00Z', {
              from_state: 'stopped',
              to_state: 'deleted',
              source: 'host',
            }),
          ],
        }),
      );
    render(<AdminSandboxHistoryPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Archive to S3 and delete' }));
    await act(async () => {});
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('uploaded to S3'));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('verified'));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/native resume/i));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('permanently delete'));
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'sandbox/one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      false,
      false,
    );
    expect(await screen.findByText(/Archiving to S3\./)).toHaveTextContent(
      'The container is deleted once the upload is verified.',
    );
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    const note = await screen.findByText(deletedNote);
    expect(note).toHaveTextContent(/archived in S3/i);
    expect(within(note).getByText(/^Oct 10, 2026, 6:02:00\sAM EDT$/)).toHaveAttribute(
      'title',
      expect.stringMatching(/\nOct 10, 2026, 10:02:00\sAM UTC$/),
    );
    expect(screen.getByText('s3://sandbox-archives/sandbox-one.tar.gz')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sandbox deleted' })).toBeDisabled();
    const timeline = screen.getByRole('list', { name: 'Sandbox history' });
    expect(within(timeline).getByText('Deleted')).toBeInTheDocument();
  });

  it('skips the deletion-status poll while the page is hidden', async () => {
    fakePollTimers();
    render(<AdminSandboxHistoryPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Archive to S3 and delete' }));
    await screen.findByText(/Archiving to S3\./);
    const reads = vi.mocked(getAdminSandboxHistory).mock.calls.length;
    setPageHidden(true);

    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads);
    await act(async () => setPageHidden(false));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads + 1);
    // That answer says the deletion is over.
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads + 1);
  });

  it('shows a verified archive receipt while container deletion waits to retry', async () => {
    const archiveKey = 's3://sandbox-archives/sandbox-one.tar.gz';
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        sandbox: sandbox({
          deletion_state: 'archived',
          deletion_requested_at: '2026-10-10T10:01:00Z',
          deletion_archive_key: archiveKey,
          deletion_sha256: 'c'.repeat(64),
          deletion_size_bytes: 98_765,
          deletion_error: 'The host could not remove the retained container.',
        }),
      }),
    );
    render(<AdminSandboxHistoryPage />);

    expect(await screen.findByText(/Archive verified in S3/)).toHaveTextContent(
      /Waiting for the host to delete the container/,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Deletion is waiting to retry: The host could not remove the retained container.',
    );
    expect(screen.getByText(archiveKey)).toHaveProperty('tagName', 'CODE');
    expect(screen.getByText(/Archive size: 98,765 bytes/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Deleting archived sandbox…' })).toBeDisabled();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it.each([
    { deletion_state: 'pending' },
    { deletion_state: 'pending', deletion_discard: true },
    { deletion_state: 'archived' },
  ] as const)(
    'says that the retries of a deletion stopped, not that it goes on (%o)',
    async (deletion) => {
      vi.mocked(getAdminSandboxHistory).mockResolvedValue(
        history({
          sandbox: sandbox({
            ...deletion,
            deletion_requested_at: '2026-10-10T10:01:00Z',
            deletion_retry_exhausted_at: '2026-10-10T16:01:00Z',
            deletion_error: 'S3 did not answer.',
          }),
        }),
      );
      render(<AdminSandboxHistoryPage />);

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Automatic deletion retries stopped. Resume deletion to continue the same request.',
      );
      expect(
        screen.queryByText(/Archiving to S3|Deleting|Waiting for the host/),
      ).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Resume deletion' })).toBeEnabled();
    },
  );

  it('asks for the phrase before deleting without an archive, and sends nothing until then', async () => {
    render(<AdminSandboxHistoryPage />);
    const control = await screen.findByRole('button', { name: 'Delete without archive' });
    expect(control).toHaveClass('ui-button-danger');
    expect(screen.getByRole('button', { name: 'Archive to S3 and delete' })).toHaveClass(
      'ui-button-danger',
    );
    fireEvent.click(control);
    const panel = screen.getByRole('group', { name: 'Delete without archive' });
    expect(panel).toHaveTextContent('cannot be recovered');
    const typed = within(panel).getByLabelText('Type the phrase below to confirm');
    expect(typed).toHaveFocus();
    const remove = within(panel).getByRole('button', {
      name: 'Permanently delete 1 sandbox owned by owner-one',
    });
    expect(remove).toBeDisabled();
    fireEvent.change(typed, { target: { value: 'delete sandbox' } });
    expect(remove).toBeDisabled();
    fireEvent.submit(typed);
    expect(confirm).not.toHaveBeenCalled();
    fireEvent.click(within(panel).getByRole('button', { name: 'Cancel' }));
    await act(async () => {});
    expect(screen.queryByRole('group', { name: 'Delete without archive' })).not.toBeInTheDocument();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it('sends nothing after a no', async () => {
    confirm.stop();
    render(<AdminSandboxHistoryPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Archive to S3 and delete' }));
    await screen.findByRole('dialog', { name: 'Archive and delete 1 sandbox' });
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    sayNo();
    await act(async () => {});
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it('sends one request after a yes', async () => {
    confirm.stop();
    render(<AdminSandboxHistoryPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Archive to S3 and delete' }));
    await screen.findByRole('dialog', { name: 'Archive and delete 1 sandbox' });
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
    sayYesTwice();
    await act(async () => {});
    expect(deleteAdminSandbox).toHaveBeenCalledOnce();
  });

  it('keeps the typed phrase when the confirmation is declined', async () => {
    confirm.mockReturnValue(false);
    render(<AdminSandboxHistoryPage />);
    deleteWithoutArchive(await screen.findByRole('button', { name: 'Delete without archive' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    // Nothing was sent, so the panel and what was typed stay for another try.
    await act(async () => {});
    const panel = screen.getByRole('group', { name: 'Delete without archive' });
    expect(within(panel).getByLabelText('Type the phrase below to confirm')).toHaveValue(
      'delete 1 sandbox',
    );
    expect(deleteAdminSandbox).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    fireEvent.click(
      within(panel).getByRole('button', {
        name: 'Permanently delete 1 sandbox owned by owner-one',
      }),
    );
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    // Once the request is sent, the panel closes.
    await waitFor(() =>
      expect(
        screen.queryByRole('group', { name: 'Delete without archive' }),
      ).not.toBeInTheDocument(),
    );
  });

  it('deletes the stopped sandbox without an archive after confirmation', async () => {
    vi.mocked(deleteAdminSandbox).mockResolvedValue({
      sandbox: sandbox({
        deletion_state: 'pending',
        deletion_discard: true,
        deletion_requested_at: '2026-10-10T10:01:00Z',
      }),
      members: [],
      observed_at: '2026-10-10T10:01:00Z',
      deletion_attempts: [],
      latest_checkpoint: null,
      terminal_activity_error: null,
    });
    render(<AdminSandboxHistoryPage />);

    deleteWithoutArchive(await screen.findByRole('button', { name: 'Delete without archive' }));
    await act(async () => {});
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/without uploading it to S3/));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/cannot be restored/));
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'sandbox/one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      false,
      true,
    );
    // The status, not the confirmation that asked for the phrase, which closes once sent.
    expect(
      await screen.findByText(/Deleting the container without an S3 archive/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Delete without archive' })).not.toBeInTheDocument();
    expect(screen.getByText(/No S3 archive is being uploaded/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Deleting without archive…' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Deletion in progress' })).toBeDisabled();
  });

  it.each([
    ['is waiting to retry', null],
    ['ran out of retries', '2026-10-10T10:00:00Z'],
  ])('gives up the archive of a request that %s', async (_name, exhaustedAt) => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        sandbox: sandbox({
          deletion_state: 'pending',
          deletion_requested_at: '2026-10-10T09:59:30Z',
          deletion_error: 'S3 did not answer.',
          deletion_retry_exhausted_at: exhaustedAt,
        }),
      }),
    );
    vi.mocked(deleteAdminSandbox).mockRejectedValue(
      new Error('The sandbox is being archived to S3 now.'),
    );
    render(<AdminSandboxHistoryPage />);

    deleteWithoutArchive(await screen.findByRole('button', { name: 'Delete without archive' }));
    await act(async () => {});
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/without uploading it to S3/));
    expect(vi.mocked(deleteAdminSandbox).mock.calls[0][4]).toBe(true);
    // What the server says when an attempt runs just then.
    expect(await screen.findByText('The sandbox is being archived to S3 now.')).toBeVisible();
  });

  it('allows a safely failed archive request to be confirmed and retried', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        sandbox: sandbox({
          deletion_state: 'failed',
          deletion_requested_at: '2026-10-10T10:01:00Z',
          deletion_error: 'S3 upload failed.',
        }),
      }),
    );
    render(<AdminSandboxHistoryPage />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Deletion failed: S3 upload failed.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry archive and delete' }));
    await act(async () => {});
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'sandbox/one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      false,
      false,
    );
    expect(await screen.findByText(/Archiving to S3\./)).toBeInTheDocument();
    expect(screen.queryByText(/Deletion failed:/)).not.toBeInTheDocument();
  });

  it.each([false, true])(
    'verifies a stale running record before deletion (discard=%s)',
    async (discard) => {
      vi.mocked(getAdminSandboxHistory).mockResolvedValue(
        history({ sandbox: sandbox({ state: 'running' }) }),
      );
      render(<AdminSandboxHistoryPage />);

      const control = await screen.findByRole('button', {
        name: discard ? 'Delete without archive' : 'Verify stopped and force delete',
      });
      if (discard) deleteWithoutArchive(control);
      else fireEvent.click(control);
      await act(async () => {});
      expect(confirm).toHaveBeenCalledWith(expect.stringContaining('stopped or dead'));
      expect(confirm).toHaveBeenCalledWith(expect.stringContaining('does not stop a running one'));
      expect(deleteAdminSandbox).toHaveBeenCalledWith(
        'sandbox/one',
        {
          generation: 4,
          container_id: 'container-one',
          last_activity_at: '2026-10-10T09:59:00Z',
        },
        expect.any(AbortSignal),
        true,
        discard,
      );
    },
  );

  it('does not force-delete a running sandbox that still has active work', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({ sandbox: sandbox({ state: 'running', active_attempt_count: 1 }) }),
    );
    render(<AdminSandboxHistoryPage />);
    expect(
      await screen.findByRole('button', { name: 'Verify stopped and force delete' }),
    ).toBeDisabled();
    expect(screen.getByText('Wait for all active turns to finish.')).toBeInTheDocument();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it.each([[{ container_id: null }, 'The retained container identity is unavailable.']] as const)(
    'blocks deletion for unsafe stopped state %j',
    async (overrides, reason) => {
      vi.mocked(getAdminSandboxHistory).mockResolvedValue(history({ sandbox: sandbox(overrides) }));
      render(<AdminSandboxHistoryPage />);

      expect(
        await screen.findByRole('button', { name: 'Archive to S3 and delete' }),
      ).toBeDisabled();
      expect(screen.getByText(reason)).toBeInTheDocument();
      expect(deleteAdminSandbox).not.toHaveBeenCalled();
    },
  );

  it('reads the sandbox again behind what it shows once a change under way has ended', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const end = changeUnderWay();
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(history());
    render(<AdminSandboxHistoryPage />);
    // A read waits for the change only so long.
    await act(() => vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS));
    await screen.findByText('Main session');
    const again = deferred<AdminSandboxHistory>();
    vi.mocked(getAdminSandboxHistory).mockReturnValueOnce(again.promise);
    await act(async () => end());
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2);
    expect(screen.getByText('Main session')).toBeInTheDocument();
    await act(async () =>
      again.resolve(history({ sandbox: sandbox({ title: 'Renamed meanwhile' }) })),
    );
    expect(screen.getAllByText('Renamed meanwhile').length).toBeGreaterThan(0);
  });

  it('says that a kept sandbox is old when it cannot be read again, not when only a later page cannot', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(history({ next_cursor: 'next+page' }));
    const visit = render(<AdminSandboxHistoryPage />);
    await screen.findByText('Main session');
    const out = new Error('Out of reach');
    vi.mocked(getAdminSandboxHistory).mockRejectedValueOnce(out);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more events' }));
    const alert = await screen.findByText(/Out of reach/);
    expect(alert).not.toHaveTextContent('previous read');
    visit.unmount();

    vi.mocked(getAdminSandboxHistory).mockRejectedValueOnce(out);
    render(<AdminSandboxHistoryPage />);
    expect(
      await screen.findByText('Out of reach. What follows is from the previous read.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Main session')).toBeInTheDocument();
  });

  it('keeps the later events it has when a read again is retried', async () => {
    const early = history({
      events: [event(1, 'created', '2026-10-10T09:00:00Z')],
      next_cursor: 'next+page',
    });
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(early);
    const visit = render(<AdminSandboxHistoryPage />);
    await screen.findByText('Main session');
    visit.unmount();

    vi.mocked(getAdminSandboxHistory)
      .mockRejectedValueOnce(new Error('Out of reach'))
      .mockResolvedValueOnce(
        history({ events: [event(2, 'started', '2026-10-10T09:01:00Z')], next_cursor: null }),
      )
      .mockResolvedValueOnce(early);
    render(<AdminSandboxHistoryPage />);
    await screen.findByText(/previous read/);
    fireEvent.click(screen.getByRole('button', { name: 'Show more events' }));
    expect(await screen.findByText('Started')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await waitFor(() => expect(getAdminSandboxHistory).toHaveBeenCalledTimes(4));
    expect(screen.getByText('Created', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('Started')).toBeInTheDocument();
  });

  it('no longer calls a sandbox old once its deletion has been polled', async () => {
    const pending = history({
      sandbox: sandbox({ deletion_state: 'pending', deletion_requested_at: observedAt }),
      next_cursor: 'next+page',
    });
    const out = new Error('Out of reach');
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(pending);
    const visit = render(<AdminSandboxHistoryPage />);
    await screen.findByText('Main session');
    visit.unmount();

    fakePollTimers();
    vi.mocked(getAdminSandboxHistory)
      .mockRejectedValueOnce(out)
      .mockResolvedValueOnce(pending)
      .mockRejectedValueOnce(out);
    render(<AdminSandboxHistoryPage />);
    await screen.findByText('Out of reach. What follows is from the previous read.');
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.queryByText(/Out of reach/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show more events' }));
    expect(await screen.findByText('Out of reach')).toBeInTheDocument();
  });

  it('clears history data when the server rejects current admin access', async () => {
    vi.mocked(getAdminSandboxHistory).mockRejectedValue(
      new APIError('FORBIDDEN', 'Admin access required', 403),
    );
    render(<AdminSandboxHistoryPage />);
    expect(
      await screen.findByRole('heading', { name: 'Admin access required' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('owner-one')).not.toBeInTheDocument();
  });

  it('deletes a cold sandbox of a removed host at once, without asking any host', async () => {
    const deleted = sandbox({
      state: 'lost',
      deletion_state: 'deleted',
      deletion_discard: true,
      deleted_at: '2026-10-10T10:01:00Z',
    });
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(
        history({
          sandbox: sandbox({
            state: 'cold',
            stop_requested_at: null,
            host_status: 'disabled',
            host_last_heartbeat_at: '2026-10-01T00:00:00Z',
          }),
        }),
      )
      .mockResolvedValue(history({ sandbox: deleted }));
    vi.mocked(deleteAdminSandbox).mockResolvedValue({
      sandbox: deleted,
      members: [],
      observed_at: '2026-10-10T10:01:00Z',
      deletion_attempts: [],
      latest_checkpoint: null,
      terminal_activity_error: null,
    });
    render(<AdminSandboxHistoryPage />);

    const discard = await screen.findByRole('button', { name: 'Delete without archive' });
    expect(discard).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Archive to S3 and delete' })).toBeDisabled();
    expect(screen.getByText(/so there is no container to archive/)).toBeInTheDocument();
    expect(screen.queryByText(/clean stop/)).not.toBeInTheDocument();

    deleteWithoutArchive(discard);
    await act(async () => {});
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('so it is deleted at once'));
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'sandbox/one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      false,
      true,
    );
    expect(await screen.findByText(/^Sandbox deleted without an S3 archive/)).toBeInTheDocument();
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2);
  });

  it('explains that a cold sandbox whose host still reports waits for its next message', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({
        sandbox: sandbox({ state: 'cold', stop_requested_at: null, host_status: 'online' }),
      }),
    );
    render(<AdminSandboxHistoryPage />);

    expect(await screen.findByRole('button', { name: 'Delete without archive' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Archive to S3 and delete' })).toBeDisabled();
    expect(
      screen.getByText(/Until then, the next message to one of its chats restores it\./),
    ).toBeInTheDocument();
    expect(screen.queryByText(/its host is gone/)).not.toBeInTheDocument();
    expect(screen.queryByText(/clean stop/)).not.toBeInTheDocument();
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });
});
