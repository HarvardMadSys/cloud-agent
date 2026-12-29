// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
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
import { APIError } from '@/lib/utils/errors';
import { adminSandboxDetail as detail, SANDBOX_OBSERVED_AT } from '@/test/adminSandboxes';
import { deferred } from '@/test/deferred';
import { REFUSALS, sayYesTwice } from '@/test/dialogs';

import { SandboxActionDialog, type SandboxAsk } from './SandboxActionDialog';
import type { SandboxAction } from './sandboxActions';

vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  restoreAdminSandboxCheckpoint: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

const AGED = 'This was read over 90 seconds ago. Check again before changing it.';
const LONG_AGO = '2026-10-01T00:00:00Z';
const CHANGES = [
  archiveAdminSandbox,
  deleteAdminSandbox,
  restoreAdminSandbox,
  restoreAdminSandboxCheckpoint,
  stopAdminSandbox,
];
const onDenied = vi.fn();
const onDone = vi.fn();
const onClose = vi.fn();
const denied = () => new APIError('FORBIDDEN', 'no', 403);

const asking = (kind: SandboxAction, ids: string[], resume = false): SandboxAsk => ({
  kind,
  targets: ids.map((id) => ({ id, title: `Task ${id}` })),
  resume,
});
const dialog = (ask: SandboxAsk) => (
  <SandboxActionDialog ask={ask} onDenied={onDenied} onDone={onDone} onClose={onClose} />
);
const yes = () => document.querySelector<HTMLButtonElement>('button[data-confirm]');
const phrase = () => screen.getByLabelText('Type the phrase below to confirm');
const type = (value: string) => fireEvent.change(phrase(), { target: { value } });
const lines = (name: string) => screen.getByRole('list', { name });

/** Opens the question, and waits until the sandboxes are read. */
async function open(ask: SandboxAsk) {
  const view = render(dialog(ask));
  await waitFor(() => expect(screen.queryByText(/^Reading the sandbox/)).not.toBeInTheDocument());
  return view;
}

function expectNothingSent() {
  for (const change of CHANGES) expect(change).not.toHaveBeenCalled();
}

function answer(of: (id: string) => Partial<AdminSandbox>) {
  vi.mocked(getAdminSandbox).mockImplementation(async (id) => detail(id, of(id)));
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.spyOn(performance, 'now').mockReturnValue(1_000);
  vi.spyOn(toast, 'success').mockReturnValue('toast');
  answer(() => ({}));
  vi.mocked(stopAdminSandbox).mockImplementation(async (id) => detail(id, { state: 'stopping' }));
  vi.mocked(deleteAdminSandbox).mockImplementation(async (id) =>
    detail(id, { deletion_state: 'pending' }),
  );
  vi.mocked(archiveAdminSandbox).mockImplementation(async (id) => detail(id));
  vi.mocked(restoreAdminSandbox).mockImplementation(async (id) => detail(id));
  vi.mocked(restoreAdminSandboxCheckpoint).mockImplementation(async (id) => detail(id));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const VERIFIED =
  'The server first verifies that its container is stopped or dead, and idle; it does not stop a running one.';
const DESTROYED =
  'Workspace files and agent session history on the server are destroyed and cannot be restored. Chat history remains.';

interface Case {
  name: string;
  kind: SandboxAction;
  sandbox: Partial<AdminSandbox>;
  resume?: boolean;
  title: string;
  question: string;
  button: string;
}
const CASES: Case[] = [
  {
    name: 'stop',
    kind: 'stop',
    sandbox: {},
    title: 'Stop this sandbox?',
    question:
      'Stop the idle sandbox shared by 2 tasks? Its workspace files are kept. New work is blocked until the server confirms the stop.',
    button: 'Stop',
  },
  {
    name: 'archive and delete a stopped sandbox',
    kind: 'delete',
    sandbox: { state: 'stopped' },
    title: 'Archive and delete this sandbox?',
    question:
      'Archive to S3 and permanently delete the stopped sandbox shared by 2 tasks? Workspace files and agent session history are uploaded to S3 and verified first. The agent’s sessions cannot be resumed. Chat history remains.',
    button: 'Archive and delete',
  },
  {
    name: 'resume a deletion whose retries stopped',
    kind: 'delete',
    resume: true,
    sandbox: { state: 'stopped', deletion_state: 'pending', deletion_retry_exhausted_at: LONG_AGO },
    title: 'Resume the deletion?',
    question:
      'Resume the existing deletion request for sandbox one, shared by 2 tasks? It keeps its first choice to archive or not, and any archive already verified.',
    button: 'Resume deletion',
  },
  {
    name: 'discard a sandbox still recorded as running',
    kind: 'discard',
    sandbox: {},
    title: 'Delete this sandbox without archive?',
    question: `Permanently delete the sandbox shared by 2 tasks without uploading it to S3? ${VERIFIED} ${DESTROYED}`,
    button: 'Permanently delete',
  },
  {
    name: 'discard a sandbox whose archive waits to be tried again',
    kind: 'discard',
    sandbox: { state: 'stopped', deletion_state: 'pending' },
    title: 'Delete this sandbox without archive?',
    question: `Permanently delete the stopped sandbox shared by 2 tasks without uploading it to S3? ${DESTROYED}`,
    button: 'Permanently delete',
  },
  {
    name: 'discard a sandbox that only its checkpoint holds, once its server is gone',
    kind: 'discard',
    sandbox: { state: 'cold', host_status: 'disabled', host_last_heartbeat_at: LONG_AGO },
    title: 'Delete this sandbox without archive?',
    question:
      'Permanently delete sandbox one, shared by 2 tasks? Only its checkpoint in S3 holds this sandbox, so it is deleted at once. The files saved in its checkpoint are lost to its tasks, and the tasks cannot continue. Their queued messages fail. Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.',
    button: 'Permanently delete',
  },
  {
    name: 'restore a lost sandbox from its checkpoint',
    kind: 'recover',
    sandbox: { state: 'lost', container_id: null, restorable: true },
    title: 'Restore this sandbox from a checkpoint?',
    question:
      'The server first checks that S3 still has the checkpoint. The next message to one of its 2 tasks then restores the sandbox. Messages that already failed are not sent again.',
    button: 'Restore',
  },
  {
    name: 'remove the entry of a sandbox that its server no longer reports',
    kind: 'archive',
    sandbox: { host_last_heartbeat_at: null },
    title: 'Remove this sandbox from the list?',
    question:
      'Remove the entry of the sandbox shared by 2 tasks from the list? No container or file is deleted, and nothing is archived to S3. It returns when the server reports the sandbox running or new work resumes.',
    button: 'Remove',
  },
  {
    name: 'remove a stopped sandbox',
    kind: 'archive',
    sandbox: { state: 'stopped' },
    title: 'Remove this sandbox from the list?',
    question:
      'Remove the stopped sandbox shared by 2 tasks from the list? Workspace files, agent sessions and chat history are kept. It returns when one of its tasks resumes.',
    button: 'Remove',
  },
  {
    name: 'put a removed sandbox back',
    kind: 'restore',
    sandbox: { state: 'stopped', archived_at: LONG_AGO },
    title: 'Put this sandbox back on the list?',
    question: 'Nothing else about it changes.',
    button: 'Put back',
  },
];

describe('the question about one sandbox', () => {
  it.each(CASES)('$name', async ({ kind, sandbox, resume, title, question, button }) => {
    answer(() => sandbox);
    await open(asking(kind, ['one'], resume));
    const shown = screen.getByRole('dialog', { name: title });
    expect(shown).toHaveTextContent('Task one one');
    expect(shown).toHaveTextContent(question);
    expect(yes()).toHaveTextContent(button);
    if (kind === 'discard') expect(yes()).toBeDisabled();
    expectNothingSent();
  });

  it.each(REFUSALS)('sends nothing after a no: %s', async (_, refuse) => {
    await open(asking('delete', ['one']));
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    refuse();
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expectNothingSent();
    expect(onDone).not.toHaveBeenCalled();
  });

  it('sends the identity that was read, once, and says what came of it', async () => {
    answer(() => ({ generation: 8, container_id: 'latest', last_activity_at: LONG_AGO }));
    await open(asking('stop', ['one']));
    sayYesTwice();
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expect(stopAdminSandbox).toHaveBeenCalledOnce();
    expect(stopAdminSandbox).toHaveBeenCalledWith(
      'one',
      { generation: 8, container_id: 'latest', last_activity_at: LONG_AGO },
      expect.any(AbortSignal),
    );
    expect(getAdminSandbox).toHaveBeenCalledOnce();
    expect(onDone).toHaveBeenCalledWith([expect.objectContaining({ status: 'requested' })]);
    expect(toast.success).toHaveBeenCalledWith('Stop requested. Waiting for the server.');
  });

  it('says why a sandbox cannot be changed, and offers a new look in the place of a yes', async () => {
    answer(() => ({ active_attempt_count: 1 }));
    await open(asking('delete', ['one']));
    expect(screen.getByRole('status')).toHaveTextContent(
      'A turn is running. Wait for it to finish.',
    );
    expect(yes()).toBeNull();
    answer(() => ({ generation: 5 }));
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(yes()).not.toBeNull());
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    expect(vi.mocked(deleteAdminSandbox).mock.calls[0][1].generation).toBe(5);
  });

  it('keeps a refusal on screen, and reads the sandbox again before another try', async () => {
    vi.mocked(deleteAdminSandbox).mockRejectedValueOnce(
      new APIError('CONFLICT', 'The exact retained container is still running.', 409),
    );
    await open(asking('delete', ['one']));
    fireEvent.click(yes()!);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The exact retained container is still running.',
    );
    expect(yes()).toBeNull();
    expect(onDone).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(yes()).not.toBeNull());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('refuses a yes to what was read over 90 seconds ago', async () => {
    await open(asking('delete', ['one']));
    // The question stood open, and has not been drawn again since.
    vi.mocked(performance.now).mockReturnValue(91_001);
    fireEvent.click(yes()!);
    await act(async () => {});
    expectNothingSent();
    expect(await screen.findByText(AGED, undefined, { timeout: 3_000 })).toBeInTheDocument();
    expect(yes()).toBeNull();
    expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled();
  });

  it('refuses the answer about another sandbox', async () => {
    vi.mocked(getAdminSandbox).mockResolvedValue(detail('another'));
    await open(asking('delete', ['one']));
    expect(screen.getByRole('status')).toHaveTextContent(
      'Another sandbox was answered. Check again.',
    );
    expect(yes()).toBeNull();
  });

  it('reads the sandbox after a Strict Mode effect cleanup aborts the first read', async () => {
    render(<StrictMode>{dialog(asking('delete', ['one']))}</StrictMode>);
    await waitFor(() => expect(yes()).not.toBeNull());
  });

  it('tells the page once access is lost, on the read and on the change', async () => {
    vi.mocked(getAdminSandbox).mockRejectedValueOnce(denied());
    render(dialog(asking('delete', ['one'])));
    await waitFor(() => expect(onDenied).toHaveBeenCalledOnce());
    cleanup();
    vi.mocked(deleteAdminSandbox).mockRejectedValue(denied());
    await open(asking('delete', ['one']));
    fireEvent.click(yes()!);
    await waitFor(() => expect(onDenied).toHaveBeenCalledTimes(2));
    expect(onDone).not.toHaveBeenCalled();
  });

  it('cannot be closed while the change is sent, which leaving the page ends', async () => {
    const pending = deferred<AdminSandboxDetail>();
    vi.mocked(deleteAdminSandbox).mockReturnValue(pending.promise);
    const view = await open(asking('delete', ['one']));
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    for (const [, refuse] of REFUSALS) refuse();
    expect(onClose).not.toHaveBeenCalled();
    const signal = vi.mocked(deleteAdminSandbox).mock.calls[0][2];
    expect(signal?.aborted).toBe(false);
    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve(detail('one')));
    expect(onDone).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe('the phrase typed for Delete without archive', () => {
  it('has to be exact, and is asked again after a new look', async () => {
    await open(asking('discard', ['one']));
    expect(screen.getByRole('dialog')).toHaveTextContent('delete 1 sandbox');
    for (const wrong of ['', 'delete', 'delete 2 sandboxes', 'Delete 1 sandbox']) {
      type(wrong);
      expect(yes()).toBeDisabled();
      fireEvent.submit(phrase().closest('form')!);
    }
    await act(async () => {});
    expectNothingSent();
    vi.mocked(deleteAdminSandbox).mockRejectedValueOnce(new APIError('CONFLICT', 'Changed', 409));
    type('delete 1 sandbox');
    fireEvent.click(yes()!);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(phrase()).toHaveValue(''));
    expect(yes()).toBeDisabled();
  });

  it.each([
    ['running', true],
    ['stopped', false],
  ] as const)('sends that nothing is archived, for a %s sandbox', async (state, running) => {
    answer(() => ({ state }));
    await open(asking('discard', ['one']));
    type('delete 1 sandbox');
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      running,
      true,
    );
  });
});

describe('several sandboxes at once', () => {
  it('changes those it can, says why the others are left alone, and keeps the results', async () => {
    answer((id) => ({ active_attempt_count: id === 'busy' ? 1 : 0 }));
    vi.mocked(stopAdminSandbox).mockImplementation(async (id) => {
      if (id === 'failed') throw new APIError('CONFLICT', 'Sandbox activity changed', 409);
      return detail(id, { state: 'stopping' });
    });
    await open(asking('stop', ['accepted', 'failed', 'busy']));
    expect(
      screen.getByRole('dialog', { name: 'Stop 2 of 3 selected sandboxes?' }),
    ).toHaveTextContent(
      '2 sandboxes with 4 tasks. 1 other selected sandbox is left alone, for the reason under it.',
    );
    expect(lines('Sandboxes')).toHaveTextContent(
      'Left alone: A turn is running. Wait for it to finish.',
    );
    expect(yes()).toHaveTextContent('Stop 2 idle sandboxes owned by owner-one');
    sayYesTwice();
    expect(await screen.findByText('1 of 3 sandboxes accepted.')).toBeInTheDocument();
    expect(stopAdminSandbox).toHaveBeenCalledTimes(2);
    const results = within(lines('Results')).getAllByRole('listitem');
    expect(results.map((line) => line.textContent)).toEqual([
      'Task accepted acceptedAccepted: Stop requested. Waiting for the server.',
      'Task failed failedFailed: Sandbox activity changed',
      'Task busy busyLeft alone: A turn is running. Wait for it to finish.',
    ]);
    expect(onDone).toHaveBeenCalledOnce();
    expect(
      vi.mocked(onDone).mock.calls[0][0].map(({ status }: { status: string }) => status),
    ).toEqual(['requested', 'failed', 'skipped']);
    // The results stay until they are closed.
    expect(onClose).not.toHaveBeenCalled();
    expect(yes()).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('counts in its title those that will be changed, and keeps to them while it sends', async () => {
    answer((id) => ({ state: 'stopped', active_attempt_count: id.startsWith('busy') ? 2 : 0 }));
    const title = () => screen.getByRole('dialog').getAttribute('aria-labelledby')!;
    const heading = () => document.getElementById(title())!.textContent;
    await open(asking('delete', ['busy-1', 'busy-2']));
    expect(heading()).toBe('Archive and delete 0 of 2 selected sandboxes?');
    expect(lines('Sandboxes')).toHaveTextContent('Left alone: 2 turns are running.');
    expect(yes()).toBeNull();
    cleanup();

    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    try {
      const sent = deferred<AdminSandboxDetail>();
      vi.mocked(deleteAdminSandbox).mockReturnValue(sent.promise);
      render(dialog(asking('delete', ['one', 'two'])));
      expect(heading()).toBe('Archive and delete 2 sandboxes?');
      await act(async () => {});
      expect(heading()).toBe('Archive and delete 2 sandboxes?');
      fireEvent.click(yes()!);
      // The readings are too old for a new question by now, but this one was answered.
      vi.mocked(performance.now).mockReturnValue(100_000);
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(heading()).toBe('Archive and delete 2 sandboxes?');
      expect(yes()).toHaveTextContent('Archive and delete 2 sandboxes owned by owner-one');
      await act(async () => sent.resolve(detail('one', { deletion_state: 'pending' })));
      expect(screen.getByText('2 of 2 sandboxes accepted.')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('never takes in a sandbox that was left alone when it was read', async () => {
    // Its server was last heard 80 seconds before: 20 seconds on, its entry counts as stale, and
    // could then be removed from the list, which nobody was asked about.
    const heard = '2026-10-10T09:58:40Z';
    answer((id) => (id === 'late' ? { host_last_heartbeat_at: heard } : { state: 'stopped' }));
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    try {
      render(dialog(asking('archive', ['one', 'two', 'late'])));
      await act(async () => {});
      expect(yes()).toHaveTextContent('Remove 2 sandboxes owned by owner-one from the list');
      vi.mocked(performance.now).mockReturnValue(21_000);
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(yes()).toHaveTextContent('Remove 2 sandboxes owned by owner-one from the list');
      fireEvent.click(yes()!);
      await act(async () => {});
      expect(vi.mocked(archiveAdminSandbox).mock.calls.map(([id]) => id)).toEqual(['one', 'two']);
    } finally {
      vi.useRealTimers();
    }
  });

  it('asks for the phrase with the number that is deleted, and says what each loses', async () => {
    const cold = { state: 'cold', restorable: true } as const;
    const gone = { host_status: 'disabled', host_last_heartbeat_at: LONG_AGO } as const;
    answer((id) => {
      if (id === 'gone') return { ...cold, ...gone };
      if (id === 'answering') return { ...cold, host_status: 'online' };
      if (id === 'never') return { state: 'provisioning', container_id: null, ...gone };
      return {};
    });
    vi.mocked(deleteAdminSandbox).mockImplementation(async (id) => {
      if (id === 'running') return detail(id, { deletion_state: 'pending' });
      const container_id = id === 'never' ? null : 'c';
      return detail(id, { state: 'lost', deletion_state: 'deleted', container_id });
    });
    await open(asking('discard', ['gone', 'answering', 'never', 'running']));
    const shown = screen.getByRole('dialog', {
      name: 'Delete 3 of 4 selected sandboxes without archive?',
    });
    // What is lost is said once, in red.
    expect(shown.textContent?.match(/cannot be re(stored|covered)/g)).toHaveLength(1);
    expect(shown).toHaveTextContent(
      'The agent’s sessions cannot be resumed. Chat history remains.',
    );
    expect(shown).toHaveTextContent('1 of them exist only as a checkpoint in S3');
    expect(shown).toHaveTextContent(
      '1 of them have no container, and their tasks cannot continue.',
    );
    expect(lines('Sandboxes')).toHaveTextContent(
      'the next message to one of its tasks restores it',
    );
    type('delete 4 sandboxes');
    expect(yes()).toBeDisabled();
    type('delete 3 sandboxes');
    fireEvent.click(yes()!);
    expect(await screen.findByText('3 of 4 sandboxes accepted.')).toBeInTheDocument();
    expect(
      vi
        .mocked(deleteAdminSandbox)
        .mock.calls.map(([id]) => id)
        .sort(),
    ).toEqual(['gone', 'never', 'running']);
    const results = lines('Results');
    expect(results).toHaveTextContent(
      'Done: Deleted at once: only its checkpoint in S3 held it, so no server was asked.',
    );
    expect(results).toHaveTextContent(
      'Done: Deleted at once: it had no container, and its server is gone.',
    );
    expect(results).toHaveTextContent('Accepted: Deletion requested. Waiting for the server.');
  });

  it('sends the flag of a stale entry only for one, and puts back only what was removed', async () => {
    answer((id) => (id === 'stale' ? { host_last_heartbeat_at: null } : { state: 'stopped' }));
    await open(asking('archive', ['stopped', 'stale']));
    fireEvent.click(yes()!);
    await screen.findByText('2 of 2 sandboxes accepted.');
    const [stopped, stale] = vi.mocked(archiveAdminSandbox).mock.calls;
    expect([stopped[0], stopped[3]]).toEqual(['stopped', undefined]);
    expect([stale[0], stale[3]]).toEqual(['stale', true]);
    cleanup();

    answer((id) => ({ archived_at: id === 'removed' ? SANDBOX_OBSERVED_AT : null }));
    await open(asking('restore', ['removed', 'listed']));
    expect(lines('Sandboxes')).toHaveTextContent('It is already on the list.');
    fireEvent.click(yes()!);
    await screen.findByText('1 of 2 sandboxes accepted.');
    expect(vi.mocked(restoreAdminSandbox).mock.calls.map(([id]) => id)).toEqual(['removed']);
  });

  const STOPPED_DISCARD = {
    state: 'stopped',
    deletion_state: 'pending',
    deletion_discard: true,
    deletion_retry_exhausted_at: LONG_AGO,
  } as const;
  const NO_ARCHIVE =
    'Its deletion without an archive was requested before, and the retries stopped. Use Resume deletion.';

  it('promises an archive for none whose stopped deletion would go on without one', async () => {
    answer((id) => {
      if (id === 'discarded') return STOPPED_DISCARD;
      return id === 'archiving' ? { ...STOPPED_DISCARD, deletion_discard: false } : {};
    });
    await open(asking('delete', ['one', 'archiving', 'discarded']));
    expect(
      screen.getByRole('dialog', { name: 'Archive and delete 2 of 3 selected sandboxes?' }),
    ).toHaveTextContent('are uploaded to S3 and verified first');
    expect(lines('Sandboxes')).toHaveTextContent(`Left alone: ${NO_ARCHIVE}`);
    fireEvent.click(yes()!);
    await screen.findByText('2 of 3 sandboxes accepted.');
    expect(vi.mocked(deleteAdminSandbox).mock.calls.map(([id]) => id)).toEqual([
      'one',
      'archiving',
    ]);
    cleanup();

    // Ticked alone it is asked about by itself, with the same promise in the title.
    await open(asking('delete', ['discarded']));
    expect(screen.getByText(NO_ARCHIVE)).toBeInTheDocument();
    expect(yes()).toBeNull();
    cleanup();
    // Its own way on says that it keeps the first choice.
    await open(asking('delete', ['discarded'], true));
    expect(screen.getByRole('dialog', { name: 'Resume the deletion?' })).toHaveTextContent(
      'It keeps its first choice to archive or not',
    );
    vi.mocked(deleteAdminSandbox).mockClear();
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
  });

  it('does not delete without archive what is archived already, nor restore what is not lost', async () => {
    const stored = { ...STOPPED_DISCARD, deletion_state: 'archived', deletion_discard: false };
    answer((id) => (id === 'stored' ? (stored as Partial<AdminSandbox>) : {}));
    await open(asking('discard', ['one', 'stored']));
    expect(lines('Sandboxes')).toHaveTextContent(
      'Left alone: Its deletion has already been requested. Use Resume deletion.',
    );
    type('delete 1 sandbox');
    fireEvent.click(yes()!);
    await screen.findByText('1 of 2 sandboxes accepted.');
    expect(vi.mocked(deleteAdminSandbox).mock.calls.map(([id]) => id)).toEqual(['one']);
    cleanup();

    const lost = { state: 'lost', container_id: null, restorable: true } as const;
    answer((id) => {
      if (id === 'lost') return lost;
      return id === 'nothing-kept' ? { ...lost, restorable: false } : {};
    });
    await open(asking('recover', ['lost', 'running', 'nothing-kept']));
    const refused = 'Only a lost sandbox that still has a checkpoint can be restored here.';
    expect(lines('Sandboxes').textContent?.split(refused)).toHaveLength(3);
    fireEvent.click(yes()!);
    await screen.findByText('1 of 3 sandboxes accepted.');
    expect(vi.mocked(restoreAdminSandboxCheckpoint).mock.calls.map(([id]) => id)).toEqual(['lost']);
  });

  it('leaves alone one that grew too old behind requests that were slow', async () => {
    const slow = Array.from({ length: 4 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(deleteAdminSandbox).mockImplementation((id) => slow[Number(id)].promise);
    await open(asking('delete', ['0', '1', '2', '3', '4']));
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledTimes(4));
    vi.mocked(performance.now).mockReturnValue(100_000);
    await act(async () =>
      slow.forEach((entry, index) =>
        entry.resolve(detail(String(index), { deletion_state: 'pending' })),
      ),
    );
    expect(await screen.findByText('4 of 5 sandboxes accepted.')).toBeInTheDocument();
    expect(lines('Results')).toHaveTextContent(`Task 4 4Left alone: ${AGED}`);
    expect(deleteAdminSandbox).toHaveBeenCalledTimes(4);
  });

  it('names one owner by name, and several by their number', async () => {
    const account = (id: string, email: string) =>
      ({
        id,
        email,
        status: 'active',
        waitlist: { purpose: '' },
        identity: { user_name: null, label: email },
      }) as AccountEntry;
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('named-1', 'ada@example.edu'), account('named-2', 'ben@example.edu')],
    });
    answer((id) => ({ user_id: id === 'three' ? 'named-2' : 'named-1' }));
    await open(asking('delete', ['one', 'two']));
    await waitFor(() =>
      expect(yes()).toHaveTextContent('Archive and delete 2 sandboxes owned by ada@example.edu'),
    );
    cleanup();
    await open(asking('delete', ['one', 'two', 'three']));
    expect(yes()).toHaveTextContent('Archive and delete 3 sandboxes owned by 2 people');
  });

  it('reads four at a time, and ends the reads when the page is left', async () => {
    const pending = Array.from({ length: 6 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(getAdminSandbox).mockImplementation((id) => pending[Number(id)].promise);
    const view = render(dialog(asking('delete', ['0', '1', '2', '3', '4', '5'])));
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(4));
    expect(screen.getByText('Reading the sandboxes…')).toBeInTheDocument();
    expect(yes()).toBeNull();
    await act(async () => pending[0].resolve(detail('0')));
    await waitFor(() => expect(getAdminSandbox).toHaveBeenCalledTimes(5));
    view.unmount();
    for (const [, signal] of vi.mocked(getAdminSandbox).mock.calls)
      expect(signal?.aborted).toBe(true);
    await act(async () => pending.forEach((entry, index) => entry.resolve(detail(String(index)))));
    expect(getAdminSandbox).toHaveBeenCalledTimes(5);
    expect(onDenied).not.toHaveBeenCalled();
  });

  it('sends no more once access is lost', async () => {
    const pending = Array.from({ length: 6 }, () => deferred<AdminSandboxDetail>());
    vi.mocked(deleteAdminSandbox).mockImplementation((id) => pending[Number(id)].promise);
    await open(asking('delete', ['0', '1', '2', '3', '4', '5']));
    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledTimes(4));
    await act(async () => pending[0].reject(denied()));
    await waitFor(() => expect(onDenied).toHaveBeenCalledOnce());
    for (const [, , signal] of vi.mocked(deleteAdminSandbox).mock.calls)
      expect(signal?.aborted).toBe(true);
    await act(async () => pending.forEach((entry, index) => entry.resolve(detail(String(index)))));
    expect(deleteAdminSandbox).toHaveBeenCalledTimes(4);
    expect(onDone).not.toHaveBeenCalled();
  });
});
