// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentJobFiles,
  listAgentJobGitChanges,
  type AgentGitWorkspaceMetadataApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { held } from '@/test/heldRequest';
import { clearWorkspaceGitCache } from './workspaceGitCache';
import { WorkspaceFiles } from './WorkspaceFiles';
import { gitStatus, workspaceDirectory, workspaceEntry } from '@/test/workspace';

// Files > Changes when the status read counted the changes and left their list out.

vi.mock('@/lib/api/agents', () => ({
  getAgentJobFiles: vi.fn(),
  getAgentJobImage: vi.fn(),
  listAgentJobGitChanges: vi.fn(),
}));

function job(thread = 'thread-a', revision = 'a'.repeat(64)) {
  return {
    id: `job-${thread}`,
    threadId: thread,
    state: 'done' as const,
    diffFiles: [],
    workspaceChangeCount: 250,
    workspaceGitRevision: revision,
  };
}

function list(...paths: string[]): AgentGitWorkspaceMetadataApi {
  return gitStatus({ branch: 'main', changes: paths.map((path) => ({ code: ' D', path })) });
}

const tab = () => screen.getByRole('tab', { name: /^Changes\s*250$/ });
const row = (name: string) => screen.queryByRole('button', { name });

beforeEach(() => {
  clearWorkspaceGitCache();
  vi.resetAllMocks();
  vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
    if (path) throw new APIError('NOT_FOUND', 'workspace path does not exist', 404);
    return workspaceDirectory({
      entries: [workspaceEntry({ path: 'src', kind: 'directory' })],
    });
  });
});
afterEach(cleanup);

it('reads the list when it is shown, and says it is loading rather than that nothing changed', async () => {
  const read = held<AgentGitWorkspaceMetadataApi>();
  vi.mocked(listAgentJobGitChanges).mockReturnValue(read.promise);
  render(<WorkspaceFiles job={job()} active />);
  await screen.findByRole('button', { name: /src/ });
  expect(listAgentJobGitChanges).not.toHaveBeenCalled();

  fireEvent.click(tab());
  expect(screen.getByRole('status')).toHaveTextContent('Loading changes…');
  expect(screen.queryByText('This run changed no files.')).not.toBeInTheDocument();

  await read.answer(list('old.ts'));
  expect(row('old.ts')).toBeVisible();
  expect(screen.queryByText('Loading changes…')).not.toBeInTheDocument();
});

it('offers another try when the list could not be read, and none when it is too long', async () => {
  vi.mocked(listAgentJobGitChanges).mockRejectedValueOnce(new Error('offline'));
  render(<WorkspaceFiles job={job()} active />);
  fireEvent.click(tab());
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the changed files');

  vi.mocked(listAgentJobGitChanges).mockRejectedValueOnce(
    new APIError('workspace_unavailable', 'output is too large', 413),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Too many files changed to list them here.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
});

it('keeps the last list while the next is read, and never shows another conversation’s', async () => {
  vi.mocked(listAgentJobGitChanges).mockResolvedValueOnce(list('first.ts'));
  const { rerender } = render(<WorkspaceFiles job={job()} active />);
  fireEvent.click(tab());
  expect(await screen.findByRole('button', { name: 'first.ts' })).toBeVisible();

  const next = held<AgentGitWorkspaceMetadataApi>();
  vi.mocked(listAgentJobGitChanges).mockReturnValueOnce(next.promise);
  rerender(<WorkspaceFiles job={job('thread-a', 'b'.repeat(64))} active />);
  expect(row('first.ts')).toBeVisible();

  const other = held<AgentGitWorkspaceMetadataApi>();
  vi.mocked(listAgentJobGitChanges).mockReturnValueOnce(other.promise);
  rerender(<WorkspaceFiles job={job('thread-b', 'c'.repeat(64))} active />);
  expect(row('first.ts')).toBeNull();
  await next.answer(list('late.ts'));
  expect(row('late.ts')).toBeNull();
  await other.answer(list('other.ts'));
  expect(row('other.ts')).toBeVisible();
});

it('reads the list for a file that is missing, to say whether the run deleted it', async () => {
  vi.mocked(listAgentJobGitChanges).mockResolvedValue(list('old.ts'));
  render(<WorkspaceFiles job={job()} active requestedPath="old.ts" />);

  expect(await screen.findByText('This file was deleted by the run.')).toBeVisible();
  expect(listAgentJobGitChanges).toHaveBeenCalledTimes(1);
});
