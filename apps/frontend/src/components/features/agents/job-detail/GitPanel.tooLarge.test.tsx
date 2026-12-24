// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentJobGit,
  getAgentJobGitMetadata,
  type AgentGitWorkspaceApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { clearWorkspaceGitCache } from '../workspace/workspaceGitCache';
import { GitPanel } from './GitPanel';
import { gitStatus } from '@/test/workspace';

// The status read said that the changes are too large, and a Refresh has read the workspace since.

vi.mock('@/lib/api/agents', () => ({
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
}));

const NOTICE = 'These changes are too large to preview here.';
const FITS: AgentGitWorkspaceApi = {
  available: true,
  revision: 'r2',
  branch: 'main',
  changes: [],
  change_count: 0,
  patch: '',
  commits: [],
  left_out: [],
};

const panel = (active: boolean, revision = 'r1') => (
  <GitPanel
    job={{
      id: 'job',
      threadId: 'job',
      repo: 'owner/repository',
      baseSha: 'abcdef1',
      branch: 'main',
      workspaceGitRevision: revision,
      workspaceGitTooLarge: true,
    }}
    active={active}
  />
);

async function refresh() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  });
}

beforeEach(() => {
  cleanup();
  clearWorkspaceGitCache();
  vi.resetAllMocks();
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue(
    gitStatus({ revision: 'r2', branch: 'main' }),
  );
});

it('keeps what Refresh read when the panel is left and opened again', async () => {
  vi.mocked(getAgentJobGit).mockResolvedValue(FITS);
  const { rerender, unmount } = render(panel(true));
  expect(screen.getByText(NOTICE)).toBeInTheDocument();
  await refresh();
  expect(await screen.findByText('No changes yet.')).toBeInTheDocument();

  rerender(panel(false));
  rerender(panel(true));
  expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
  expect(screen.queryByText(NOTICE)).not.toBeInTheDocument();

  unmount();
  render(panel(true));
  expect(screen.queryByText(NOTICE)).not.toBeInTheDocument();
  expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
});

it('says so again when a later status read finds the changes too large', async () => {
  vi.mocked(getAgentJobGit).mockResolvedValue(FITS);
  const { rerender } = render(panel(true));
  await refresh();
  expect(await screen.findByText('No changes yet.')).toBeInTheDocument();

  rerender(panel(true, 'r3'));

  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
});

it('keeps saying so when Refresh finds them too large still', async () => {
  vi.mocked(getAgentJobGit).mockRejectedValue(
    new APIError('workspace_unavailable', 'workspace command output is too large', 413),
  );
  const { rerender } = render(panel(true));
  await refresh();
  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
  expect(getAgentJobGit).toHaveBeenCalledTimes(1);

  rerender(panel(false));
  rerender(panel(true));
  expect(screen.getByText(NOTICE)).toBeInTheDocument();
  expect(getAgentJobGit).toHaveBeenCalledTimes(1);
});
