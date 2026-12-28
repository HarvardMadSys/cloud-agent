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
import { lookupAccounts } from '@/lib/api/accountLookup';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { answerConfirmations, sayNo, sayYesTwice } from '@/test/dialogs';
import { defaultRunningTurns } from '@/test/accounts';
import { expectReady } from '@/test/heldRequest';

vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

import { BatchSandboxManagement } from './BatchSandboxManagement';
import type { SandboxObservation } from './present';

const observedAt = '2026-10-10T10:00:00Z';
function detail(id: string, overrides: Partial<AdminSandbox> = {}): AdminSandboxDetail {
  return {
    observed_at: observedAt,
    sandbox: {
      ...SANDBOX_DEFAULTS,
      id,
      origin_thread_id: `thread-${id}`,
      title: `Session ${id}`,
      user_id: 'owner-one',
      repo: 'org/repo',
      project_name: null,
      project_repositories: [],
      host: 'host-one',
      state: 'running',
      container_id: `container-${id}`,
      container_name: id,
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

function observation(id: string, overrides: Partial<AdminSandbox> = {}): SandboxObservation {
  return {
    sandbox: detail(id, overrides).sandbox,
    observedAtMs: 1_000,
    serverObservedAt: observedAt,
  };
}
const onDenied = vi.fn();
const onChanged = vi.fn();
const onCompleted = vi.fn();
const onBusyChange = vi.fn();
function controls(selected: SandboxObservation[], nowMs = 1_000) {
  return (
    <BatchSandboxManagement
      selected={selected}
      nowMs={nowMs}
      onDenied={onDenied}
      onChanged={onChanged}
      onCompleted={onCompleted}
      onBusyChange={onBusyChange}
    />
  );
}
const ACTION_LABELS: Record<string, string> = {
  stop: 'Stop idle sandboxes',
  delete: 'Archive to S3 and delete',
  discard: 'Delete without archive',
  archive: 'Remove from inventory',
  restore: 'Restore to inventory',
};
/** The row's button for an action; choosing it reads the selected sandboxes again. */
function actionButton(action: string) {
  const row = screen.getByRole('region', { name: 'Batch sandbox operations' });
  return within(row).getByRole('button', { name: ACTION_LABELS[action] });
}
function choose(action: string) {
  fireEvent.click(actionButton(action));
}
const VERBS: Record<string, (sandboxes: string) => string> = {
  stop: (sandboxes) => `Stop ${sandboxes}`,
  delete: (sandboxes) => `Archive and delete ${sandboxes}`,
  discard: (sandboxes) => `Permanently delete ${sandboxes}`,
  archive: (sandboxes) => `Remove ${sandboxes} from inventory`,
  restore: (sandboxes) => `Restore ${sandboxes} to inventory`,
};
/** The apply button's name: the verb, the sandboxes in the right number, and their one owner. */
function applyName(count: number, action = 'delete', owner = 'owner-one') {
  const noun = action === 'stop' ? 'idle sandbox' : 'sandbox';
  const sandboxes = `${count} ${noun}${count === 1 ? '' : 'es'}`;
  return VERBS[action](count ? `${sandboxes} owned by ${owner}` : sandboxes);
}
function applyButton(count: number, action = 'delete') {
  return screen.getByRole('button', { name: applyName(count, action) });
}
/** What deleting without an archive asks to have typed first. */
function discardPhrase(count: number) {
  return `delete ${count} sandbox${count === 1 ? '' : 'es'}`;
}
async function review(count: number, action = 'delete') {
  choose(action);
  // Delete without archive holds its button until the phrase is typed.
  await waitFor(() =>
    action === 'discard'
      ? expect(applyButton(count, action)).toBeInTheDocument()
      : expectReady(applyButton(count, action)),
  );
}
/** Apply the reviewed batch, typing the phrase first where the action asks for it. */
function apply(count: number, action = 'delete') {
  if (action === 'discard')
    fireEvent.change(screen.getByLabelText('Type the phrase below to confirm'), {
      target: { value: discardPhrase(count) },
    });
  fireEvent.click(applyButton(count, action));
}
function mutations() {
  return [archiveAdminSandbox, deleteAdminSandbox, restoreAdminSandbox, stopAdminSandbox];
}

let confirm: ReturnType<typeof answerConfirmations>;

beforeEach(() => {
  vi.resetAllMocks();
  vi.spyOn(performance, 'now').mockReturnValue(1_000);
  confirm = answerConfirmations();
  vi.mocked(getAdminSandbox).mockImplementation(async (id) => detail(id));
  vi.mocked(stopAdminSandbox).mockImplementation(async (id) => detail(id, { state: 'stopping' }));
  vi.mocked(deleteAdminSandbox).mockImplementation(async (id) =>
    detail(id, { deletion_state: 'pending' }),
  );
  vi.mocked(archiveAdminSandbox).mockImplementation(async (id) =>
    detail(id, { archived_at: observedAt }),
  );
  vi.mocked(restoreAdminSandbox).mockImplementation(async (id) => detail(id));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('choosing a batch action', () => {
  it('opens with no action chosen and nothing to review or apply until one is', async () => {
    render(controls([observation('one'), observation('two')]));
    for (const action of Object.keys(ACTION_LABELS)) {
      expectReady(actionButton(action));
      expect(actionButton(action)).toHaveAttribute('aria-pressed', 'false');
      // The shared button's own height, 44px on touch: a height utility here would override it.
      expect(actionButton(action)).toHaveClass('ui-button');
      expect(actionButton(action).className).not.toMatch(/\b(min-)?h-\d/);
    }
    expect(screen.queryByRole('list', { name: 'Sandbox batch review' })).not.toBeInTheDocument();
    expect(getAdminSandbox).not.toHaveBeenCalled();
    choose('stop');
    expect(actionButton('stop')).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByRole('list', { name: 'Sandbox batch review' })).toBeInTheDocument();
    expect(getAdminSandbox).toHaveBeenCalledTimes(2);
  });

  it('shows no row of actions while nothing is selected', () => {
    const { container } = render(controls([]));
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    ['stop', 1, 'Stop 1 idle sandbox owned by owner-one', false],
    ['stop', 2, 'Stop 2 idle sandboxes owned by owner-one', false],
    ['delete', 1, 'Archive and delete 1 sandbox owned by owner-one', true],
    ['delete', 3, 'Archive and delete 3 sandboxes owned by owner-one', true],
    ['archive', 2, 'Remove 2 sandboxes owned by owner-one from inventory', false],
  ] as const)(
    'names %s of %i in its button, red only for a deletion',
    async (action, count, name, red) => {
      vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
        detail(id, action === 'archive' ? { state: 'stopped' } : {}),
      );
      render(controls(['a', 'b', 'c'].slice(0, count).map((id) => observation(id))));
      await review(count, action);
      const button = screen.getByRole('button', { name });
      expect(button).toHaveClass(red ? 'ui-button-danger' : 'ui-button-secondary');
      expect(button).not.toHaveClass(red ? 'ui-button-secondary' : 'ui-button-danger');
    },
  );

  it('names one owner by name, and several owners by their number', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [
        {
          id: 'owner-one',
          email: 'ada@example.edu',
          email_verified: true,
          status: 'active',
          is_admin: false,
          waitlist: {
            status: 'approved',
            purpose: '',
            review_reason: null,
            version: 1,
            submitted_at: null,
            reviewed_at: null,
          },
          created_at: observedAt,
          running_turns: defaultRunningTurns,
        },
      ],
    });
    const view = render(controls([observation('one')]));
    await review(1, 'delete');
    expectReady(
      await screen.findByRole('button', {
        name: 'Archive and delete 1 sandbox owned by ada@example.edu',
      }),
    );
    view.unmount();

    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, { user_id: `owner-${id}` }),
    );
    render(controls([observation('one'), observation('two')]));
    choose('delete');
    expectReady(
      await screen.findByRole('button', {
        name: 'Archive and delete 2 sandboxes owned by 2 people',
      }),
    );
  });

  it('deletes without an archive only once its phrase is typed out exactly', async () => {
    render(controls([observation('one'), observation('two')]));
    await review(2, 'discard');
    const panel = screen.getByRole('group', { name: 'Delete without archive' });
    expect(panel).toHaveTextContent('cannot be recovered');
    expect(within(panel).getByText('delete 2 sandboxes')).toBeInTheDocument();
    const remove = applyButton(2, 'discard');
    expect(remove).toHaveClass('ui-button-danger');
    expect(remove).toBeDisabled();
    const typed = screen.getByLabelText('Type the phrase below to confirm');
    for (const wrong of ['delete 1 sandbox', 'Delete 2 sandboxes', 'delete 2']) {
      fireEvent.change(typed, { target: { value: wrong } });
      expect(remove).toBeDisabled();
      fireEvent.submit(typed);
    }
    expect(confirm).not.toHaveBeenCalled();
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();

    fireEvent.change(typed, { target: { value: 'delete 2 sandboxes' } });
    expectReady(remove);
    fireEvent.click(remove);
    // The confirmation with the full consequences still follows.
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining('destroyed without an S3 archive and cannot be restored'),
    );
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['one', 'two']));
    expect(deleteAdminSandbox).toHaveBeenCalledTimes(2);
  });

  it('keeps the typed phrase when the confirmation is declined', async () => {
    confirm.mockReturnValue(false);
    render(controls([observation('one'), observation('two')]));
    await review(2, 'discard');
    apply(2, 'discard');
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    await act(async () => {});
    expect(screen.getByLabelText('Type the phrase below to confirm')).toHaveValue(
      'delete 2 sandboxes',
    );
    expectReady(applyButton(2, 'discard'));
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
  });
});

describe('reviewed batch sandbox changes', () => {
  it('uses newly reviewed fences, skips busy sandboxes, and retains partial failures without retrying', async () => {
    const latestActivity = '2026-10-10T10:00:01Z';
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, {
        generation: 8,
        container_id: `latest-${id}`,
        last_activity_at: latestActivity,
        active_attempt_count: id === 'busy' ? 1 : 0,
      }),
    );
    vi.mocked(stopAdminSandbox).mockImplementation(async (id) => {
      if (id === 'failed') throw new APIError('CONFLICT', 'Sandbox activity changed', 409);
      return detail(id, { state: 'stopping' });
    });
    render(controls(['accepted', 'failed', 'busy'].map((id) => observation(id))));
    await review(2, 'stop');
    expect(screen.getByText(/Wait for all active turns to finish/)).toBeInTheDocument();
    expect(mutations().every((operation) => vi.mocked(operation).mock.calls.length === 0)).toBe(
      true,
    );

    apply(2, 'stop');
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['accepted']));
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/4 (member )?sessions/));
    for (const id of ['accepted', 'failed']) {
      expect(stopAdminSandbox).toHaveBeenCalledWith(
        id,
        { generation: 8, container_id: `latest-${id}`, last_activity_at: latestActivity },
        expect.any(AbortSignal),
      );
    }
    expect(stopAdminSandbox).toHaveBeenCalledTimes(2);
    expect(await screen.findByText(/Sandbox activity changed/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('1 of 3 sandboxes accepted');
    expect(
      within(screen.getByRole('list', { name: 'Sandbox batch results' })).getByText(/Skipped/i),
    ).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledOnce();
    expect(onBusyChange).toHaveBeenLastCalledWith(false);
  });

  it('counts one sandbox and one session in the singular, and names an untitled one once', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, { title: null, member_count: 1 }),
    );
    render(controls([observation('solo', { title: null, member_count: 1 })]));
    expect(screen.getByText('1 sandbox selected')).toBeInTheDocument();
    await review(1);
    const reviewed = screen.getByRole('list', { name: 'Sandbox batch review' });
    expect(reviewed).toHaveTextContent(/^solo: Ready · 1 member session$/);
    apply(1);
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['solo']));
    expect(confirm).toHaveBeenCalledWith(
      expect.stringMatching(
        /^Archive to S3 and delete for 1 sandbox shared by 1 member session\? /,
      ),
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Batch finished. 1 of 1 sandbox accepted.',
    );
    expect(screen.getByRole('list', { name: 'Sandbox batch results' })).toHaveTextContent(
      /^solo: requested — /,
    );
  });

  it('sends nothing after a no', async () => {
    confirm.stop();
    render(controls([observation('one'), observation('two')]));
    await review(2);
    apply(2);
    await screen.findByRole('dialog', { name: 'Archive and delete 2 sandboxes' });
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    sayNo();
    await act(async () => {});
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
    expect(onChanged).not.toHaveBeenCalled();
    expect(onCompleted).not.toHaveBeenCalled();
  });

  it('sends each sandbox once after a yes', async () => {
    confirm.stop();
    render(controls([observation('one'), observation('two')]));
    await review(2);
    apply(2);
    await screen.findByRole('dialog', { name: 'Archive and delete 2 sandboxes' });
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
    sayYesTwice();
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['one', 'two']));
    expect(deleteAdminSandbox).toHaveBeenCalledTimes(2);
  });

  it('requires another review once reviewed details expire', async () => {
    const selected = [observation('one')];
    const view = render(controls(selected));
    await review(1);
    view.rerender(controls(selected, 91_001));
    expect(applyButton(0)).toBeDisabled();
    expect(screen.getByText(/Refresh details before changing this sandbox/)).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
  });

  it('rechecks review age after a long confirmation before submitting any mutation', async () => {
    render(controls([observation('one')]));
    await review(1);
    confirm.mockImplementation(() => {
      vi.mocked(performance.now).mockReturnValue(91_001);
      return true;
    });
    apply(1);
    expect(await screen.findByRole('status')).toHaveTextContent('0 of 1 sandbox accepted');
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
    expect(onChanged).not.toHaveBeenCalled();
    expect(onCompleted).not.toHaveBeenCalled();
    expect(screen.getByRole('list', { name: 'Sandbox batch results' })).toHaveTextContent(
      'Refresh details before changing this sandbox',
    );
  });

  it('clears the previous review when the action or selection changes', async () => {
    const one = [observation('one')];
    const view = render(controls(one));
    await review(1);
    choose('stop');
    expect(screen.queryByRole('list', { name: 'Sandbox batch review' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: applyName(1) })).not.toBeInTheDocument();
    await review(1, 'stop');
    view.rerender(controls([observation('two')]));
    expect(screen.queryByRole('list', { name: 'Sandbox batch review' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: applyName(1, 'stop') })).not.toBeInTheDocument();
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
  });

  it('refuses a detail response for a different sandbox while allowing a valid reviewed row', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id === 'wrong' ? 'another-sandbox' : id),
    );
    render(controls([observation('valid'), observation('wrong')]));
    await review(1);
    expect(screen.getByRole('list', { name: 'Sandbox batch review' })).toHaveTextContent(
      'Sandbox identity changed. Review it again.',
    );
    apply(1);
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['valid']));
    expect(deleteAdminSandbox).toHaveBeenCalledOnce();
    expect(vi.mocked(deleteAdminSandbox).mock.calls[0][0]).toBe('valid');
    expect(getAdminSandbox).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['delete', false],
    ['discard', true],
  ] as const)(
    'submits exact delete flags for %s and a reviewed running container',
    async (action, discard) => {
      render(controls([observation('one')]));
      await review(1, action);
      apply(1, action);
      await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['one']));
      expect(deleteAdminSandbox).toHaveBeenCalledWith(
        'one',
        { generation: 4, container_id: 'container-one', last_activity_at: observedAt },
        expect.any(AbortSignal),
        true,
        discard,
      );
      await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
      if (discard)
        expect(confirm).toHaveBeenCalledWith(expect.stringContaining('without an S3 archive'));
      expect(stopAdminSandbox).not.toHaveBeenCalled();
    },
  );

  it('removes stopped and stale entries from inventory using the appropriate fence and stale flag', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      id === 'stale'
        ? detail(id, { host_last_heartbeat_at: null })
        : detail(id, { state: 'stopped', container_id: null, terminal_count: null }),
    );
    render(controls([observation('stopped'), observation('stale')]));
    await review(2, 'archive');
    apply(2, 'archive');
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['stopped', 'stale']));
    expect(archiveAdminSandbox).toHaveBeenCalledWith(
      'stopped',
      { generation: 4, container_id: null, last_activity_at: observedAt },
      expect.any(AbortSignal),
    );
    expect(archiveAdminSandbox).toHaveBeenCalledWith(
      'stale',
      { generation: 4, container_id: 'container-stale', last_activity_at: observedAt },
      expect.any(AbortSignal),
      true,
    );
    expect(deleteAdminSandbox).not.toHaveBeenCalled();
  });

  it('restores only reviewed entries already removed from inventory', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, { state: 'stopped', archived_at: id === 'removed' ? observedAt : null }),
    );
    render(controls([observation('removed'), observation('present')]));
    await review(1, 'restore');
    apply(1, 'restore');
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['removed']));
    expect(restoreAdminSandbox).toHaveBeenCalledOnce();
    expect(restoreAdminSandbox).toHaveBeenCalledWith(
      'removed',
      { generation: 4, container_id: 'container-removed', last_activity_at: observedAt },
      expect.any(AbortSignal),
    );
  });

  it('bounds detail review concurrency and aborts outstanding reads on unmount', async () => {
    const pending = Array.from({ length: 6 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(getAdminSandbox).mockImplementation((id) => pending[Number(id)].promise);
    const view = render(controls(pending.map((_, index) => observation(String(index)))));
    choose('delete');
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(4));
    expect(screen.getByRole('status')).toHaveTextContent('Reviewing sandboxes…');
    for (const action of Object.keys(ACTION_LABELS)) {
      expect(actionButton(action)).toHaveAttribute('aria-disabled', 'true');
    }
    await act(async () => pending[0].resolve(detail('0')));
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(5));
    view.unmount();
    for (const [, signal] of vi.mocked(getAdminSandbox).mock.calls)
      expect(signal?.aborted).toBe(true);
    await act(async () =>
      pending.slice(1).forEach((entry, index) => entry.resolve(detail(String(index + 1)))),
    );
    expect(getAdminSandbox).toHaveBeenCalledTimes(5);
    expect(onChanged).not.toHaveBeenCalled();
    expect(onDenied).not.toHaveBeenCalled();
  });

  it('aborts review and stops queued reads after authorization is lost', async () => {
    const pending = Array.from({ length: 6 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(getAdminSandbox).mockImplementation((id) => pending[Number(id)].promise);
    render(controls(pending.map((_, index) => observation(String(index)))));
    choose('delete');
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(4));
    await act(async () => pending[0].reject(new APIError('FORBIDDEN', 'no', 403)));
    await waitFor(() => expect(onDenied).toHaveBeenCalledOnce());
    for (const [, signal] of vi.mocked(getAdminSandbox).mock.calls)
      expect(signal?.aborted).toBe(true);
    await act(async () =>
      pending.slice(1).forEach((entry, index) => entry.resolve(detail(String(index + 1)))),
    );
    expect(getAdminSandbox).toHaveBeenCalledTimes(4);
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
  });

  it('aborts mutations and stops queued changes after authorization is lost', async () => {
    const pending = Array.from({ length: 6 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(deleteAdminSandbox).mockImplementation((id) => pending[Number(id)].promise);
    render(controls(pending.map((_, index) => observation(String(index)))));
    await review(6);
    apply(6);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledTimes(4));
    await act(async () => pending[0].reject(new APIError('FORBIDDEN', 'no', 403)));
    await waitFor(() => expect(onDenied).toHaveBeenCalledOnce());
    for (const [, , signal] of vi.mocked(deleteAdminSandbox).mock.calls)
      expect(signal?.aborted).toBe(true);
    await act(async () =>
      pending.slice(1).forEach((entry, index) => entry.resolve(detail(String(index + 1)))),
    );
    expect(deleteAdminSandbox).toHaveBeenCalledTimes(4);
    expect(onChanged).not.toHaveBeenCalled();
    expect(onCompleted).not.toHaveBeenCalled();
  });

  it('aborts pending mutations on unmount and ignores their late results', async () => {
    const pending = deferred<AdminSandboxDetail>();
    vi.mocked(deleteAdminSandbox).mockReturnValue(pending.promise);
    const view = render(controls([observation('one')]));
    await review(1);
    apply(1);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    const signal = vi.mocked(deleteAdminSandbox).mock.calls[0][2];
    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve(detail('one', { deletion_state: 'pending' })));
    expect(onChanged).not.toHaveBeenCalled();
    expect(onCompleted).not.toHaveBeenCalled();
    expect(onDenied).not.toHaveBeenCalled();
  });
});

describe('cold sandboxes in a batch', () => {
  const longAgo = '2026-10-01T00:00:00Z';
  const cold = {
    gone: { state: 'cold', host_status: 'disabled', host_last_heartbeat_at: longAgo },
    reporting: { state: 'cold', host_status: 'online', host_last_heartbeat_at: observedAt },
  } as const;

  it('deletes cold sandboxes whose host is gone at once and says why the others were skipped', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, id === 'running' ? {} : id === 'gone' ? cold.gone : cold.reporting),
    );
    vi.mocked(deleteAdminSandbox).mockImplementation(async (id) =>
      id === 'gone'
        ? detail(id, { state: 'lost', deletion_state: 'deleted', deletion_discard: true })
        : detail(id, { deletion_state: 'pending', deletion_discard: true }),
    );
    render(controls(['gone', 'reporting', 'running'].map((id) => observation(id))));
    await review(2, 'discard');
    const reviewList = screen.getByRole('list', { name: 'Sandbox batch review' });
    expect(reviewList).toHaveTextContent('the next message to one of its chats restores it');
    expect(reviewList).not.toHaveTextContent('clean stop');

    apply(2, 'discard');
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['gone', 'running']));
    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining('1 other selected sandbox is skipped; the review lists why.'),
    );
    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining('1 of them exist only as a checkpoint in S3'),
    );
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'gone',
      { generation: 4, container_id: 'container-gone', last_activity_at: observedAt },
      expect.any(AbortSignal),
      false,
      true,
    );
    expect(deleteAdminSandbox).not.toHaveBeenCalledWith(
      'reporting',
      expect.anything(),
      expect.anything(),
      expect.anything(),
      expect.anything(),
    );
    const results = screen.getByRole('list', { name: 'Sandbox batch results' });
    expect(results).toHaveTextContent(
      'completed — Deleted at once: only its checkpoint in S3 held it, so no host was asked.',
    );
    expect(results).toHaveTextContent('requested — Deletion requested. Waiting for the host.');
    expect(results).toHaveTextContent(/skipped — Only its checkpoint in S3 holds this sandbox/);
    expect(screen.getByRole('status')).toHaveTextContent(
      'Batch finished. 2 of 3 sandboxes accepted. 1 skipped; each says why below.',
    );
  });

  it('says what is lost with sandboxes that have no container, and skips one still waited for', async () => {
    const without = { container_id: null, host_status: 'online' } as const;
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, {
        ...without,
        ...(id === 'never'
          ? { state: 'provisioning' }
          : id === 'invalid'
            ? { state: 'lost', restorable: true }
            : { state: 'cold', restorable: true, awaited: 'restore' }),
      }),
    );
    vi.mocked(deleteAdminSandbox).mockImplementation(async (id) =>
      detail(id, { ...without, state: 'lost', deletion_state: 'deleted', deletion_discard: true }),
    );
    render(controls(['never', 'invalid', 'retried'].map((id) => observation(id))));
    await review(2, 'discard');
    expect(screen.getByRole('list', { name: 'Sandbox batch review' })).toHaveTextContent(
      'To delete the sandbox, first have its chats deleted.',
    );

    apply(2, 'discard');
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['never', 'invalid']));
    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining(
        '2 of them have no container, and their chats cannot continue. The files saved in the checkpoint of 1 of these are lost to their chats.',
      ),
    );
    expect(confirm).not.toHaveBeenCalledWith(
      expect.stringContaining('exist only as a checkpoint in S3'),
    );
    expect(screen.getByRole('list', { name: 'Sandbox batch results' })).toHaveTextContent(
      'Deleted at once: it had no container, and its host is gone.',
    );
  });

  it('skips cold sandboxes when archiving, since there is no container to archive', async () => {
    vi.mocked(getAdminSandbox).mockImplementation(async (id) =>
      detail(id, id === 'gone' ? cold.gone : {}),
    );
    render(controls([observation('gone'), observation('running')]));
    await review(1);
    expect(screen.getByRole('list', { name: 'Sandbox batch review' })).toHaveTextContent(
      'so there is no container to archive. Use Delete without archive',
    );
    apply(1);
    await waitFor(() => expect(onCompleted).toHaveBeenCalledWith(['running']));
    expect(deleteAdminSandbox).toHaveBeenCalledOnce();
  });

  it('reports every skipped sandbox even when none can be applied any more', async () => {
    render(controls([observation('one'), observation('two')]));
    await review(2);
    // The review ages between the last render and the click.
    vi.mocked(performance.now).mockReturnValue(91_001);
    apply(2);

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Batch finished. 0 of 2 sandboxes accepted. 2 skipped; each says why below.',
    );
    const results = screen.getByRole('list', { name: 'Sandbox batch results' });
    expect(
      within(results).getAllByText(/Refresh details before changing this sandbox/),
    ).toHaveLength(2);
    expect(confirm).not.toHaveBeenCalled();
    for (const operation of mutations()) expect(operation).not.toHaveBeenCalled();
  });
});
