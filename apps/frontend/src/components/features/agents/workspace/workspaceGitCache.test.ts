import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentJobGit,
  getAgentJobGitMetadata,
  listAgentJobGitChanges,
  type AgentGitWorkspaceApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import {
  clearWorkspaceGitCache,
  loadWorkspaceChanges,
  loadWorkspaceGit,
} from './workspaceGitCache';
import { held } from '@/test/heldRequest';

vi.mock('@/lib/api/agents', () => ({
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  listAgentJobGitChanges: vi.fn(),
}));

const revisionA = 'a'.repeat(64);
const revisionB = 'b'.repeat(64);

function target(id: string, revision = revisionA, sandboxId = 'asbx_shared') {
  return { id, sandboxId, threadId: `thread-${id}`, workspaceGitRevision: revision };
}

function view(revision = revisionA): AgentGitWorkspaceApi {
  return {
    available: true,
    revision,
    branch: 'agent/work',
    changes: [{ code: ' M', path: 'src/app.ts' }],
    change_count: 1,
    patch: 'diff --git a/src/app.ts b/src/app.ts\n',
    commits: [],
  };
}

beforeEach(() => {
  clearWorkspaceGitCache();
  vi.resetAllMocks();
});

describe('workspace Git cache', () => {
  it('coalesces concurrent Fork siblings sharing a workspace revision and reuses that view when the Changes panel is reopened', async () => {
    const resolve = held<AgentGitWorkspaceApi>();
    vi.mocked(getAgentJobGit).mockReturnValue(resolve.promise);

    const first = loadWorkspaceGit(target('job-one'));
    const sibling = loadWorkspaceGit(target('job-two'));
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
    resolve.resolve(view());

    await expect(first).resolves.toEqual(view());
    await expect(sibling).resolves.toEqual(view());

    // A reopen that missed the cache would read again and get another object.
    vi.mocked(getAgentJobGit).mockResolvedValue(view());
    const reopened = await loadWorkspaceGit(target('job-one'));
    expect(reopened).toBe(await first);
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
    expect(getAgentJobGitMetadata).not.toHaveBeenCalled();
  });

  it('invalidates on revision change and evicts rejected reads', async () => {
    vi.mocked(getAgentJobGit)
      .mockResolvedValueOnce(view(revisionA))
      .mockRejectedValueOnce(new Error('temporary'))
      .mockResolvedValueOnce(view(revisionB));

    await loadWorkspaceGit(target('job-one', revisionA));
    await expect(loadWorkspaceGit(target('job-one', revisionB))).rejects.toThrow('temporary');
    await expect(loadWorkspaceGit(target('job-one', revisionB))).resolves.toEqual(view(revisionB));
    expect(getAgentJobGit).toHaveBeenCalledTimes(3);
  });

  it('keeps a refusal for size until the workspace changes or the reader refreshes', async () => {
    const tooLarge = new APIError('workspace_unavailable', 'output is too large', 413);
    vi.mocked(getAgentJobGit).mockRejectedValue(tooLarge);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(view(revisionA));

    await expect(loadWorkspaceGit(target('job-one'))).rejects.toBe(tooLarge);
    await expect(loadWorkspaceGit(target('job-two'))).rejects.toBe(tooLarge);
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);

    await expect(loadWorkspaceGit(target('job-one'), { refresh: true })).rejects.toBe(tooLarge);
    expect(getAgentJobGit).toHaveBeenCalledTimes(2);

    vi.mocked(getAgentJobGit).mockResolvedValue(view(revisionB));
    await expect(loadWorkspaceGit(target('job-one', revisionB))).resolves.toEqual(view(revisionB));
  });

  it('reads the list of changes once for each revision, apart from the full view', async () => {
    const changes = [{ code: '??', path: 'logs/run-0000.log' }];
    vi.mocked(listAgentJobGitChanges).mockImplementation(async () => ({
      available: true,
      revision: revisionA,
      branch: 'agent/work',
      changes,
    }));

    await expect(loadWorkspaceChanges(target('job-one'))).resolves.toBe(changes);
    await expect(loadWorkspaceChanges(target('job-two'))).resolves.toBe(changes);
    expect(listAgentJobGitChanges).toHaveBeenCalledTimes(1);

    await loadWorkspaceChanges(target('job-one', revisionB));
    expect(listAgentJobGitChanges).toHaveBeenCalledTimes(2);
    expect(getAgentJobGit).not.toHaveBeenCalled();
  });

  it('does not take a workspace that has gone for one without changes', async () => {
    vi.mocked(listAgentJobGitChanges).mockResolvedValue({
      available: false,
      branch: '',
      changes: [],
    });

    await expect(loadWorkspaceChanges(target('job-one'))).rejects.toThrow('not available');
    await expect(loadWorkspaceChanges(target('job-one'))).rejects.toThrow('not available');
    expect(listAgentJobGitChanges).toHaveBeenCalledTimes(2);
  });

  it('refreshes metadata first and shares the refreshed full result', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
      available: true,
      revision: revisionB,
      branch: 'agent/work',
      changes: [{ code: ' M', path: 'src/app.ts' }],
      change_count: 1,
    });
    vi.mocked(getAgentJobGit).mockResolvedValue(view(revisionB));

    const refreshed = await loadWorkspaceGit(target('job-one', revisionA), { refresh: true });
    const sibling = await loadWorkspaceGit(target('job-two', revisionB));

    expect(refreshed).toEqual(view(revisionB));
    expect(sibling).toBe(refreshed);
    expect(getAgentJobGitMetadata).toHaveBeenCalledWith('job-one');
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
  });

  it('bounds retained full views with least-recently-used eviction', async () => {
    vi.mocked(getAgentJobGit).mockImplementation(async (id) => {
      const number = Number(id.slice('job-'.length));
      return view(String(number).repeat(64));
    });

    for (let index = 0; index <= 8; index += 1) {
      await loadWorkspaceGit(target(`job-${index}`, String(index).repeat(64)));
    }
    expect(getAgentJobGit).toHaveBeenCalledTimes(9);

    await loadWorkspaceGit(target('job-0', '0'.repeat(64)));
    expect(getAgentJobGit).toHaveBeenCalledTimes(10);
  });

  it('does not ask for a full view when refreshed metadata says unavailable', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
      available: false,
      branch: '',
      changes: [],
      change_count: 0,
    });

    await expect(loadWorkspaceGit(target('job-one'), { refresh: true })).resolves.toMatchObject({
      available: false,
      patch: '',
      commits: [],
    });
    expect(getAgentJobGit).not.toHaveBeenCalled();
  });
});
