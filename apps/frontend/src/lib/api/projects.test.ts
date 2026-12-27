import { beforeEach, describe, expect, it, vi } from 'vitest';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { expectRequestsMatchContract } from './__tests__/contract';
import {
  addMemory,
  clearMemories,
  getMemories,
  setMemoryEnabled,
  setNativeImport,
  updateMemory,
} from './agentMemory';
import { fetchWithAuth } from './client';
import {
  createNamedProject,
  deleteNamedProject,
  getNamedProject,
  getNamedProjectEnvironment,
  listNamedProjects,
  saveNamedProjectEnvironment,
  updateNamedProject,
} from './projects';
import { lastCall } from './responseTestSupport';
import { agentMemory } from '@/test/responses';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const PROJECT_ID = 'aproj_a1b2c3d4e5f6a1b2';
const PROJECT_KEY = namedProjectKey(PROJECT_ID);

function answer(body: unknown, status = 200) {
  vi.mocked(fetchWithAuth).mockImplementation(
    async () => new Response(body === null ? null : JSON.stringify(body), { status }),
  );
}

describe('named projects and project memory API client', () => {
  beforeEach(() => {
    vi.mocked(fetchWithAuth).mockReset();
  });

  it('sends OpenAPI-compliant project CRUD, built-in environment, and memory requests', async () => {
    const sampleProject = {
      id: PROJECT_ID,
      name: 'Checkout Stack',
      revision: 1,
      repositories: [
        { repo: 'org-a/api', mount_path: 'org-a__api', ordinal: 0 },
        { repo: 'org-b/api', mount_path: 'org-b__api', ordinal: 1 },
      ],
      task_count: 2,
      active_count: 0,
      last_activity_at: null,
      created_at: '2026-12-25T00:00:00Z',
      updated_at: '2026-12-25T00:00:00Z',
    };

    answer({ projects: [sampleProject] });
    expect(await listNamedProjects()).toHaveLength(1);

    answer(sampleProject);
    await getNamedProject(PROJECT_ID);
    await createNamedProject({
      name: 'Checkout Stack',
      repositories: [{ repo: 'org-a/api' }, { repo: 'org-b/api', mount_path: 'payments_api' }],
    });
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/named-projects',
      init: { method: 'POST' },
    });

    await updateNamedProject(PROJECT_ID, {
      revision: 1,
      name: 'Checkout v2',
      repositories: [{ repo: 'org-a/api', mount_path: 'api' }],
    });

    const envEnvelope = {
      environment: {
        id: null,
        repo: null,
        project_id: PROJECT_ID,
        name: 'Checkout v2',
        revision: 0,
        setup_script: '',
        start_script: '',
        verify_script: '',
        update_script: '',
        actions: [],
        variables: [],
      },
      globals: {
        id: null,
        repo: null,
        name: 'Global',
        revision: 0,
        setup_script: '',
        start_script: '',
        verify_script: '',
        update_script: '',
        actions: [],
        variables: [],
      },
    };
    answer(envEnvelope);
    await getNamedProjectEnvironment(PROJECT_ID);
    await saveNamedProjectEnvironment(PROJECT_ID, {
      revision: 0,
      setup_script: 'cd /workspace/api && make test',
      start_script: '',
      verify_script: '',
      update_script: '',
      actions: [{ id: 'act_1', name: 'Test', command: 'pytest', cwd: '' }],
      variables: [
        {
          name: 'API_PORT',
          secret: false,
          phase: 'both',
          operation: 'replace',
          value: '8080',
        },
      ],
    });

    answer({
      project_id: PROJECT_ID,
      conversations_action: 'archive',
      affected_conversations: 2,
    });
    await deleteNamedProject(PROJECT_ID, 'archive');
    expect(lastCall().path).toBe(`/v1/agent/named-projects/${PROJECT_ID}?conversations=archive`);

    const mem = agentMemory({
      id: 'amem_p1',
      repo: null,
      content: 'Keep OpenAPI synced.',
      version: 2,
    });
    answer({ repo: null, project_id: PROJECT_ID, enabled: true, memories: [mem], archived: [] });
    await getMemories(PROJECT_KEY);
    expect(lastCall().path).toBe(`/v1/agent/memories?project_id=${PROJECT_ID}`);

    answer(mem, 201);
    await addMemory(PROJECT_KEY, 'Keep OpenAPI synced.');
    expect(lastCall().body).toEqual({
      repo: null,
      project_id: PROJECT_ID,
      content: 'Keep OpenAPI synced.',
    });

    answer(mem);
    await updateMemory(mem, 'Keep schemas synced.', PROJECT_KEY);
    answer({ repo: null, project_id: PROJECT_ID, enabled: false, memories: [], archived: [] });
    await setMemoryEnabled(PROJECT_KEY, false);
    await setNativeImport(PROJECT_KEY, true);
    answer(null, 204);
    await clearMemories(PROJECT_KEY);
    expect(lastCall().path).toBe(`/v1/agent/memories?project_id=${PROJECT_ID}`);

    expectRequestsMatchContract();
  });
});
