// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { jobRow } from '@/test/agentJobs';
import { displayJob } from '@/test/displayJob';
import { fileChanges, fileRestore } from '@/test/fileRestores';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { listFileRestores, previewFileRestore, restoreFiles } from '@/lib/api/agents/fileRestores';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';
import { onWorkspaceGitNews } from '@/components/features/agents/workspace/workspaceGitNews';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../restore/RestoredLine';
import '../restore/RestoreFilesDialog';

answerQueue('ajob_1', 'succeeded');

const SAVED: Partial<AgentJobApi> = { files_saved: true, created_at: '2026-12-27T10:00:00Z' };
const CHANGES = fileChanges({
  changes: { count: 1, paths: ['src/main.py'] },
  goes: { count: 1_200, paths: ['a.txt', 'b.txt'] },
});

function page(row: Partial<AgentJobApi> = SAVED, job: Partial<AgentJob> = {}) {
  return (
    <JobDetail
      job={displayJob({
        events: [{ kind: 'message', text: 'Done.', attemptNo: 1 }],
        ...job,
      })}
      threadJobs={[jobRow({ id: 'ajob_1', thread_id: 'ajob_1', state: 'succeeded', ...row })]}
    />
  );
}

const action = () => screen.getByRole('button', { name: 'Restore files' });
const dialog = () => screen.getByRole('dialog');
/** Until its code is there, the dialog has no question. */
const opened = () => waitFor(() => expect(dialog()).toHaveAccessibleName(/\?$/));
const inDialog = (name: string) => within(dialog()).getByRole('button', { name });

beforeEach(() => {
  vi.mocked(listFileRestores).mockResolvedValue([]);
  vi.mocked(previewFileRestore).mockResolvedValue(CHANGES);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('offers and asks nothing where the service saves no files', () => {
  render(page({ files_saved: null }));
  expect(screen.queryByRole('button', { name: 'Restore files' })).not.toBeInTheDocument();
  expect(listFileRestores).not.toHaveBeenCalled();
});

it.each([
  [{ files_saved: false, files_not_saved: 'too_large' as const }, {}, /they are too large/],
  [SAVED, { archivedAt: '2026-12-27T11:00:00Z' }, /Unarchive this task/],
])('says why a run’s files cannot be restored', async (row, job, reason) => {
  render(page(row, job));
  expect(action()).toHaveAttribute('aria-disabled', 'true');
  fireEvent.pointerEnter(action());
  expect(await screen.findByRole('tooltip')).toHaveTextContent(reason);
  fireEvent.click(action());
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('shows what would change, restores on a yes, and offers to put the files back', async () => {
  const touched = vi.fn();
  const stop = onWorkspaceGitNews(touched);
  const preview = deferred<typeof CHANGES>();
  vi.mocked(previewFileRestore).mockReturnValueOnce(preview.promise);
  vi.mocked(restoreFiles).mockResolvedValue(fileRestore());
  render(page());
  fireEvent.click(action());

  await opened();
  expect(dialog()).toHaveAccessibleName('Restore files to before run 1?');
  expect(dialog()).toHaveTextContent('Comparing the files…');
  fireEvent.click(inDialog('Restore files'));
  expect(restoreFiles).not.toHaveBeenCalled();
  preview.resolve(CHANGES);
  expect(await within(dialog()).findByText('1,200 files will be deleted')).toBeInTheDocument();
  expect(dialog()).toHaveTextContent('a.txtb.txtand 1,198 more');
  expect(dialog()).toHaveTextContent('1 file will go back to its earlier contentssrc/main.py');

  vi.mocked(listFileRestores).mockResolvedValue([fileRestore()]);
  fireEvent.click(inDialog('Restore files'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(restoreFiles).toHaveBeenCalledExactlyOnceWith('ajob_1', expect.any(String), undefined);
  expect(touched).toHaveBeenCalledWith({ threadId: 'ajob_1' });
  stop();

  expect(await screen.findByText(/Files restored to before run 1\./)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Put back' }));
  await opened();
  expect(dialog()).toHaveAccessibleName('Put the files back?');
  expect(previewFileRestore).toHaveBeenLastCalledWith('ajob_1', 'restore-1');
  await within(dialog()).findByText('1,200 files will be deleted');
  fireEvent.click(inDialog('Put back'));
  await waitFor(() =>
    expect(restoreFiles).toHaveBeenLastCalledWith('ajob_1', expect.any(String), 'restore-1'),
  );
});

it('compares again after a refusal, before the same request can be sent once more', async () => {
  vi.mocked(restoreFiles).mockRejectedValueOnce(
    new APIError('workspace_not_ready', 'Another task is using these files.', 409),
  );
  render(page());
  fireEvent.click(action());
  await opened();
  await within(dialog()).findByText('1,200 files will be deleted');
  const again = deferred<typeof CHANGES>();
  vi.mocked(previewFileRestore).mockReturnValueOnce(again.promise);
  fireEvent.click(inDialog('Restore files'));
  expect(await within(dialog()).findByRole('alert')).toHaveTextContent('Another task is using');
  expect(inDialog('Restore files')).toHaveAttribute('aria-disabled', 'true');
  again.resolve(fileChanges({ goes: { count: 3, paths: ['c.txt'] } }));
  expect(await within(dialog()).findByText('3 files will be deleted')).toBeInTheDocument();
  vi.mocked(restoreFiles).mockResolvedValueOnce(fileRestore());
  fireEvent.click(inDialog('Restore files'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const [first, second] = vi.mocked(restoreFiles).mock.calls;
  expect(second).toEqual(first);
});

it('makes a new request where the files were used since the last one', async () => {
  vi.mocked(restoreFiles).mockRejectedValueOnce(
    new APIError('restore_outdated', 'The files were used since.', 409),
  );
  render(page());
  fireEvent.click(action());
  await opened();
  await within(dialog()).findByText('1,200 files will be deleted');
  fireEvent.click(inDialog('Restore files'));
  await within(dialog()).findByRole('alert');
  await within(dialog()).findByText('1,200 files will be deleted');
  vi.mocked(restoreFiles).mockResolvedValueOnce(fileRestore());
  fireEvent.click(inDialog('Restore files'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const [first, second] = vi.mocked(restoreFiles).mock.calls;
  expect(second![1]).not.toBe(first![1]);
});

it('takes the comparison away while a run goes on, and makes it anew after it', async () => {
  const { rerender } = render(page());
  fireEvent.click(action());
  await opened();
  await within(dialog()).findByText('1,200 files will be deleted');
  rerender(page({ ...SAVED, state: 'running' }, { state: 'running' }));
  expect(dialog()).toHaveTextContent('Wait for the run to finish.');
  expect(inDialog('Restore files')).toHaveAttribute('aria-disabled', 'true');
  rerender(page());
  await within(dialog()).findByText('1,200 files will be deleted');
  expect(previewFileRestore).toHaveBeenCalledTimes(2);
});

it('says that an undoing of an undoing restored the files, and moves focus to its button', async () => {
  const first = fileRestore();
  const undone = fileRestore({ id: 'restore-2', reverses: 'restore-1' });
  const redone = fileRestore({ id: 'restore-3', reverses: 'restore-2' });
  vi.mocked(listFileRestores).mockResolvedValue([undone, first]);
  vi.mocked(restoreFiles).mockResolvedValue(redone);
  render(page());
  const again = await screen.findByRole('button', { name: 'Restore again' });
  again.focus();
  fireEvent.click(again);
  await opened();
  expect(dialog()).toHaveAccessibleName('Restore the files again?');
  await within(dialog()).findByText('1,200 files will be deleted');
  vi.mocked(listFileRestores).mockResolvedValue([redone, undone, first]);
  fireEvent.click(inDialog('Restore again'));
  const back = await screen.findByRole('button', { name: 'Put back' });
  expect(screen.getAllByText(/Files restored to before run 1\./)).toHaveLength(2);
  await waitFor(() => expect(back).toHaveFocus());
});

it('only explains when there is nothing to restore, and compares again after a failure', async () => {
  vi.mocked(previewFileRestore)
    .mockRejectedValueOnce(new APIError('files_not_restored', 'It took too long.', 409))
    .mockResolvedValueOnce(fileChanges());
  render(page());
  fireEvent.click(action());
  await opened();
  expect(await within(dialog()).findByRole('alert')).toHaveTextContent('It took too long.');
  expect(inDialog('Restore files')).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(inDialog('Retry'));
  expect(await within(dialog()).findByText('The files are already as they were.')).toBeVisible();
  expect(within(dialog()).queryByRole('button', { name: 'Restore files' })).toBeNull();
  fireEvent.click(inDialog('Close'));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

const LOST = fileRestore({
  id: 'lost',
  complete: false,
  reversible: false,
  finished_at: null,
  changes: fileChanges(),
});

it('compares before it sends a restore again whose answer never came', async () => {
  vi.mocked(listFileRestores).mockResolvedValue([LOST]);
  vi.mocked(restoreFiles).mockImplementationOnce(async () => {
    const restored = fileRestore({ id: 'lost' });
    vi.mocked(listFileRestores).mockResolvedValue([restored]);
    return restored;
  });
  render(page());
  expect(await screen.findByText(/It is not known whether/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await opened();
  await within(dialog()).findByText('1,200 files will be deleted');
  expect(restoreFiles).not.toHaveBeenCalled();
  fireEvent.click(inDialog('Restore files'));
  expect(await screen.findByText(/Files restored to before run 1\./)).toBeInTheDocument();
  expect(restoreFiles).toHaveBeenCalledExactlyOnceWith('ajob_1', 'lost', null);
});

it('still says that nobody knows what became of a restore that nobody waits for', async () => {
  const given = { complete: false, reversible: false, unknown: true };
  vi.mocked(listFileRestores).mockResolvedValue([fileRestore(given)]);
  render(page());
  expect(await screen.findByText(/It is not known whether/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
});

it('learns by itself what became of one that left nothing to do', async () => {
  vi.mocked(listFileRestores).mockResolvedValue([LOST]);
  vi.mocked(previewFileRestore).mockResolvedValue(fileChanges());
  vi.mocked(restoreFiles).mockResolvedValue(fileRestore({ id: 'lost' }));
  render(page());
  const retry = await screen.findByRole('button', { name: 'Retry' });
  vi.mocked(listFileRestores).mockResolvedValue([fileRestore({ id: 'lost' })]);
  fireEvent.click(retry);
  expect(await screen.findByText(/Files restored to before run 1\./)).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(restoreFiles).toHaveBeenCalledExactlyOnceWith('ajob_1', 'lost', null);
});

it('names another task’s restore, and offers no change while a run goes on', async () => {
  const other = fileRestore({ thread_id: 'other', turn_no: 4 });
  vi.mocked(listFileRestores).mockResolvedValue([other]);
  render(page({ ...SAVED, state: 'running' }, { state: 'running' }));
  expect(await screen.findByText(/before run 4 of another task/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Put back' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Restore files' })).not.toBeInTheDocument();
});

it('restores the files of a chat that lost its session, once its run has ended', async () => {
  const unended = 'a run on these files has not ended on the server yet';
  vi.mocked(restoreFiles)
    .mockRejectedValueOnce(new APIError('files_in_use', 'What the server says.', 409))
    .mockResolvedValueOnce(fileRestore());
  render(page({ ...SAVED, state: 'failed' }, { state: 'failed', nativeState: 'lost' }));
  fireEvent.click(action());
  await opened();
  await within(dialog()).findByText('1,200 files will be deleted');
  fireEvent.click(inDialog('Restore files'));
  expect(await within(dialog()).findByRole('alert')).toHaveTextContent(unended);
  await within(dialog()).findByText('1,200 files will be deleted');
  fireEvent.click(inDialog('Restore files'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});
