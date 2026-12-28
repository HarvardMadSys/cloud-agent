// @vitest-environment jsdom
import { answerQueue, navigation } from '@/test/jobDetailPage';
import { jobRow } from '@/test/agentJobs';
import { displayJob } from '@/test/displayJob';
import { fileChanges, fileRestore } from '@/test/fileRestores';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { forkAgentJob, type AgentJobApi } from '@/lib/api/agents';
import { listFileRestores, previewFileRestore, restoreFiles } from '@/lib/api/agents/fileRestores';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { JobDetail } from './JobDetail';

answerQueue('run-3', 'succeeded');

const CHANGES = fileChanges({ goes: { count: 2, paths: ['a.txt', 'b.txt'] } });
const FORK = { id: 'ajob_fork', thread_id: 'fork' } as never;

const row = (turn: number, fields: Partial<AgentJobApi> = {}) =>
  jobRow({
    id: `run-${turn}`,
    thread_id: 'run-1',
    turn_no: turn,
    state: 'succeeded',
    created_at: `2026-12-27T1${turn}:00:00Z`,
    files_saved: true,
    ...fields,
  });

/** Run 2 failed, so rewinding run 3's message leaves out both. */
function open(second: Partial<AgentJobApi> = {}, first: Partial<AgentJobApi> = {}) {
  const turn = (turnNo: number, state: 'done' | 'failed') => ({
    jobId: `run-${turnNo}`,
    turnNo,
    state,
    forkable: state === 'done',
    messages: [
      { id: turnNo, role: 'user' as const, content: `Question ${turnNo}`, jobId: `run-${turnNo}` },
    ],
    events: [{ kind: 'message' as const, text: `Answer ${turnNo}`, attemptNo: 1 }],
  });
  render(
    <JobDetail
      job={displayJob({
        id: 'run-3',
        threadId: 'run-1',
        turnNo: 3,
        prompt: 'Question 3',
        sandboxId: 'asbx_1',
        workspaceShared: true,
        nativeForkAvailable: true,
        historyTurns: [turn(1, 'done'), turn(2, 'failed')],
        events: [{ kind: 'message', text: 'Done.', attemptNo: 1 }],
      })}
      userId="alice"
      threadJobs={[row(1, first), row(2, { state: 'failed', ...second }), row(3)]}
    />,
  );
  fireEvent.click(
    within(screen.getByLabelText('Run 3')).getByRole('button', { name: 'Edit & rewind' }),
  );
}

const dialog = () => screen.getByRole('dialog');
const button = (name: string) => within(dialog()).getByRole('button', { name });
const choice = () => within(dialog()).findByRole('checkbox', { name: /Also restore the files/ });
const listed = () => within(dialog()).findByText('2 files will be deleted');

// The first download of its code may take longer than a test waits.
beforeAll(() => import('./restore/RewindDialog'));

beforeEach(() => {
  vi.mocked(listFileRestores).mockResolvedValue([]);
  vi.mocked(previewFileRestore).mockResolvedValue(CHANGES);
  vi.mocked(forkAgentJob).mockResolvedValue(FORK);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('offers no files where the service saves none', () => {
  open({ files_saved: null });
  expect(within(dialog()).queryByRole('checkbox')).not.toBeInTheDocument();
  expect(dialog()).toHaveTextContent('Rewinding does not undo file changes.');
});

it('offers no files when the run it goes back to is not among the runs read', () => {
  open({}, { id: 'run-0' });
  expect(within(dialog()).queryByRole('checkbox')).not.toBeInTheDocument();
});

it('leaves the files alone unless asked', async () => {
  open();
  expect(await choice()).not.toBeChecked();
  expect(dialog()).not.toHaveTextContent('Rewinding does not undo file changes.');
  fireEvent.click(button('Fork and edit'));
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/ajob_fork'));
  expect(previewFileRestore).not.toHaveBeenCalled();
  expect(restoreFiles).not.toHaveBeenCalled();
});

it('says why the files cannot be restored, and still rewinds', async () => {
  open({ files_saved: false, files_not_saved: 'too_large' });
  expect(await choice()).toBeDisabled();
  expect(await choice()).toHaveAccessibleDescription(/they are too large/);
  fireEvent.click(button('Fork and edit'));
  await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('run-1', { rewind: true }));
});

it('restores the files to where the kept conversation ends, and only then forks', async () => {
  const preview = deferred<typeof CHANGES>();
  vi.mocked(previewFileRestore).mockReturnValueOnce(preview.promise);
  const restored = deferred<ReturnType<typeof fileRestore>>();
  vi.mocked(restoreFiles).mockReturnValueOnce(restored.promise);
  open();
  fireEvent.click(await choice());
  expect(await choice()).toHaveAccessibleName('Also restore the files to before run 2');
  expect(previewFileRestore).toHaveBeenCalledWith('run-2', undefined);
  // Nothing goes ahead before the owner sees what would change.
  fireEvent.click(button('Restore and edit'));
  expect(restoreFiles).not.toHaveBeenCalled();
  preview.resolve(CHANGES);
  await listed();

  fireEvent.click(button('Restore and edit'));
  expect(restoreFiles).toHaveBeenCalledExactlyOnceWith('run-2', expect.any(String), undefined);
  expect(button('Restoring…')).toHaveAttribute('aria-busy', 'true');
  expect(forkAgentJob).not.toHaveBeenCalled();
  restored.resolve(fileRestore({ job_id: 'run-2', turn_no: 2 }));
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/ajob_fork'));
  expect(forkAgentJob).toHaveBeenCalledExactlyOnceWith('run-1', { rewind: true });
});

it.each([
  [
    'was refused',
    () =>
      vi
        .mocked(restoreFiles)
        .mockRejectedValueOnce(
          new APIError('workspace_not_ready', 'Another task is using these files.', 409),
        ),
    'Another task is using these files.',
    true,
  ],
  [
    'reached only some files',
    () => vi.mocked(restoreFiles).mockResolvedValueOnce(fileRestore({ complete: false })),
    'Only some files were restored, so the task was not rewound.',
    false,
  ],
])('forks nothing when the restore %s, and offers it again', async (_what, fail, words, same) => {
  fail();
  open();
  fireEvent.click(await choice());
  await listed();
  fireEvent.click(button('Restore and edit'));
  expect(await within(dialog()).findByRole('alert')).toHaveTextContent(words);
  expect(forkAgentJob).not.toHaveBeenCalled();

  await listed();
  vi.mocked(restoreFiles).mockResolvedValueOnce(fileRestore());
  fireEvent.click(button('Restore and edit'));
  await waitFor(() => expect(forkAgentJob).toHaveBeenCalledOnce());
  const [first, second] = vi.mocked(restoreFiles).mock.calls;
  expect(second![1] === first![1]).toBe(same);
});

it('rewinds without the files once the choice is taken back', async () => {
  vi.mocked(restoreFiles).mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Lost'));
  open();
  fireEvent.click(await choice());
  await listed();
  fireEvent.click(button('Restore and edit'));
  await within(dialog()).findByRole('alert');
  fireEvent.click(await choice());
  expect(within(dialog()).queryByRole('alert')).not.toBeInTheDocument();
  expect(dialog()).not.toHaveTextContent('will be deleted');

  // Chosen again, it shows no old error, and does nothing by itself,
  // whatever became of the first request.
  vi.mocked(previewFileRestore).mockResolvedValue(fileChanges());
  fireEvent.click(await choice());
  expect(await within(dialog()).findByText('The files are already as they were.')).toBeVisible();
  expect(within(dialog()).queryByRole('alert')).not.toBeInTheDocument();
  expect(forkAgentJob).not.toHaveBeenCalled();
  fireEvent.click(button('Fork and edit'));
  await waitFor(() => expect(forkAgentJob).toHaveBeenCalledOnce());
  expect(restoreFiles).toHaveBeenCalledOnce();
});

it.each([
  ['was done, and the files changed since', '2026-12-27T14:00:01Z', false],
  ['was not finished', null, true],
])('asks anew only if the request without an answer %s', async (_what, finished_at, same) => {
  vi.mocked(restoreFiles).mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Lost'));
  open();
  fireEvent.click(await choice());
  await listed();
  fireEvent.click(button('Restore and edit'));
  await within(dialog()).findByRole('alert');
  await listed();
  const [[, sent]] = vi.mocked(restoreFiles).mock.calls as [[string, string]];
  vi.mocked(listFileRestores).mockResolvedValue([
    fileRestore({ id: sent, job_id: 'run-2', turn_no: 2, finished_at }),
  ]);
  vi.mocked(restoreFiles).mockResolvedValueOnce(fileRestore());
  fireEvent.click(button('Restore and edit'));
  await waitFor(() => expect(forkAgentJob).toHaveBeenCalledOnce());
  expect(vi.mocked(restoreFiles).mock.calls[1]![1] === sent).toBe(same);
});

it('forks nothing for an owner who left while the files were restored', async () => {
  const restored = deferred<ReturnType<typeof fileRestore>>();
  vi.mocked(restoreFiles).mockReturnValueOnce(restored.promise);
  open();
  fireEvent.click(await choice());
  await listed();
  fireEvent.click(button('Restore and edit'));
  cleanup();
  await act(async () => restored.resolve(fileRestore()));
  expect(forkAgentJob).not.toHaveBeenCalled();
});
