import { describe, expect, it } from 'vitest';
import {
  apiRepo,
  createTarget,
  isNamedProject,
  isTemporaryWorkspace,
  namedProjectId,
  namedProjectKey,
  projectKey,
  TEMPORARY_WORKSPACE,
} from '@/lib/temporaryWorkspace';
import { newTaskRequest } from '../composer/newTaskRequest';
import { watchPullRequestPrompt } from '../conversation/watchPullRequest';
import { filterGitWorkspaceByMount, gitRepoPills } from '../job-detail/GitRepoFilterBar';
import type { AgentJob } from '../types';
import { isValidMountPath, resolveProjectMounts } from './projectMounts';

describe('Named Project workspace keys and mount disambiguation', () => {
  it('separates Named Projects from single repositories and Temporary Workspaces', () => {
    const key = namedProjectKey('aproj_1234567890abcdef');
    expect(key).toBe(':project:aproj_1234567890abcdef');
    expect(isNamedProject(key)).toBe(true);
    expect(namedProjectId(key)).toBe('aproj_1234567890abcdef');
    expect(isTemporaryWorkspace(key)).toBe(false);
    expect(isTemporaryWorkspace(TEMPORARY_WORKSPACE)).toBe(true);
    expect(projectKey(null, 'aproj_1234567890abcdef')).toBe(key);
    expect(projectKey('org/web', null)).toBe('org/web');
    expect(projectKey(null, null)).toBe(TEMPORARY_WORKSPACE);
    expect(apiRepo(key)).toBeNull();
    expect(createTarget(key)).toEqual({ project_id: 'aproj_1234567890abcdef' });
    expect(createTarget('org/web')).toEqual({ repo: 'org/web' });
    expect(createTarget(TEMPORARY_WORKSPACE)).toEqual({ repo: null });
  });

  it('auto-disambiguates colliding repository basenames and validates custom aliases', () => {
    const single = resolveProjectMounts([{ repo: 'org-a/api' }]);
    expect(single[0]).toMatchObject({
      mountPath: 'api',
      defaultMount: 'api',
      custom: false,
      invalidMount: false,
      duplicateMount: false,
    });

    const colliding = resolveProjectMounts([
      { repo: 'org-a/api' },
      { repo: 'org-b/api' },
      { repo: 'org-a/web', customMount: 'frontend' },
    ]);
    expect(colliding.map((r) => r.mountPath)).toEqual(['org-a__api', 'org-b__api', 'frontend']);
    expect(colliding[2]?.custom).toBe(true);
    expect(colliding.every((r) => !r.invalidMount && !r.duplicateMount)).toBe(true);

    const dup = resolveProjectMounts([
      { repo: 'org-a/svc', customMount: 'shared' },
      { repo: 'org-b/web', customMount: 'SHARED' },
    ]);
    expect(dup[0]?.duplicateMount).toBe(true);
    expect(dup[1]?.duplicateMount).toBe(true);

    expect(isValidMountPath('api_v2.service-1')).toBe(true);
    expect(isValidMountPath('../escape')).toBe(false);
    expect(isValidMountPath('-flag')).toBe(false);
    expect(isValidMountPath('uploads')).toBe(false);
    expect(isValidMountPath('.git')).toBe(false);
  });

  it('builds a project_id job creation payload without single-repo branch or environment_id', () => {
    const payload = newTaskRequest(
      {
        temporary: false,
        repo: namedProjectKey('aproj_1234567890abcdef'),
        chosenSkills: null,
        attachments: { ids: [] },
        mcp: { bindings: [] },
        ssh: { serverIds: [] },
        plugins: [],
        runtime: 'claude-code',
        requestFields: { model: 'claude-sonnet-4-5', model_connection_id: 'mconn_1' },
        branch: 'stale-branch-that-must-be-ignored',
        environmentSelection: {
          environment_id: 'env_1',
          environment_revision: 2,
          global_revision: 1,
        },
        effort: '',
      },
      'Coordinate schema migration across api and web',
    );

    expect(payload).toEqual({
      project_id: 'aproj_1234567890abcdef',
      task_prompt: 'Coordinate schema migration across api and web',
      runtime: 'claude-code',
      model: 'claude-sonnet-4-5',
      model_connection_id: 'mconn_1',
    });
    expect('repo' in payload).toBe(false);
    expect('base_ref' in payload).toBe(false);
    expect('environment_id' in payload).toBe(false);
  });

  it('filters multi-repo live Git diffs, commits, and left-out files per mount_path', () => {
    const files = [
      { path: 'api/main.py', add: 4, del: 1, lines: [] },
      { path: 'api/schema.py', add: 2, del: 0, lines: [] },
      { path: 'web/app.tsx', add: 5, del: 2, lines: [] },
    ];
    const live = {
      available: true,
      revision: 'rev-multi',
      branch: 'agent/athr_1',
      changes: [],
      change_count: 3,
      patch: '',
      commits: [
        { sha: '111', short_sha: '111', subject: 'api commit', author: 'a', authored_at: '' },
        { sha: '222', short_sha: '222', subject: 'web commit', author: 'a', authored_at: '' },
      ],
      left_out: [{ path: 'web/huge.bin', reason: 'unreadable' as const }],
      repositories: [
        {
          mount_path: 'api',
          repo: 'org/api',
          base_sha: null,
          revision: 'r1',
          branch: 'agent/athr_1',
          changes: [],
          change_count: 2,
          patch: '',
          commits: [
            { sha: '111', short_sha: '111', subject: 'api commit', author: 'a', authored_at: '' },
          ],
          left_out: [],
        },
        {
          mount_path: 'web',
          repo: 'org/web',
          base_sha: null,
          revision: 'r2',
          branch: 'agent/athr_1',
          changes: [],
          change_count: 2,
          patch: '',
          commits: [
            { sha: '222', short_sha: '222', subject: 'web commit', author: 'a', authored_at: '' },
          ],
          left_out: [{ path: 'web/huge.bin', reason: 'unreadable' as const }],
        },
      ],
    };

    const pills = gitRepoPills(live, files);
    expect(pills).toEqual([
      { mountPath: 'api', repo: 'org/api', count: 2 },
      { mountPath: 'web', repo: 'org/web', count: 2 },
    ]);

    const onlyApi = filterGitWorkspaceByMount(live, files, 'api');
    expect(onlyApi.files.map((f) => f.path)).toEqual(['api/main.py', 'api/schema.py']);
    expect(onlyApi.view?.commits.map((c) => c.subject)).toEqual(['api commit']);
    expect(onlyApi.view?.left_out).toEqual([]);

    const onlyWeb = filterGitWorkspaceByMount(live, files, 'web');
    expect(onlyWeb.files.map((f) => f.path)).toEqual(['web/app.tsx']);
    expect(onlyWeb.view?.commits.map((c) => c.subject)).toEqual(['web commit']);
    expect(onlyWeb.view?.left_out).toHaveLength(1);
  });

  it('generates a coordinated multi-PR REST watch & merge prompt mentioning every mounted repo', () => {
    const job = {
      id: 'ajob_1',
      threadId: 'athr_1',
      turnNo: 1,
      title: 'Sync API and Web',
      state: 'done',
      conversationState: 'idle',
      repo: namedProjectKey('aproj_1234567890abcdef'),
      projectId: 'aproj_1234567890abcdef',
      projectName: 'Checkout Stack',
      repositories: [
        { repo: 'org/api', mountPath: 'api', ordinal: 0 },
        { repo: 'org/web', mountPath: 'web', ordinal: 1 },
      ],
      workspacePullRequests: [
        {
          repo: 'org/api',
          number: 101,
          url: 'https://github.com/org/api/pull/101',
          draft: false,
        },
        {
          repo: 'org/web',
          number: 202,
          url: 'https://github.com/org/web/pull/202',
          draft: false,
        },
      ],
      baseSha: '',
      branch: 'agent/athr_1',
      runtime: 'claude-code',
      model: 'claude-sonnet-4-5',
      attempts: [],
      events: [],
      diffFiles: [],
    } as AgentJob;

    const prompt = watchPullRequestPrompt(job);
    expect(prompt).toContain('org/api #101: https://github.com/org/api/pull/101');
    expect(prompt).toContain('`/workspace/api`');
    expect(prompt).toContain('org/web #202: https://github.com/org/web/pull/202');
    expect(prompt).toContain('`/workspace/web`');
    expect(prompt).toContain('gh api repos/<owner>/<repo>/pulls/N');
  });
});
