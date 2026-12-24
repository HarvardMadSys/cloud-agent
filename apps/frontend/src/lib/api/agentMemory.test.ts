import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectRequestsMatchContract } from './__tests__/contract';
import {
  addMemory,
  approveMemory,
  clearMemories,
  deleteMemory,
  getMemories,
  getMemoryProjects,
  restoreMemory,
  setMemoryEnabled,
  setNativeImport,
  updateMemory,
  type AgentMemory,
} from './agentMemory';
import { fetchWithAuth } from './client';
import { lastCall } from './responseTestSupport';
import { agentMemory } from '@/test/responses';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const memory: AgentMemory = agentMemory({
  id: 'amem/1',
  repo: 'acme/app',
  content: 'Run make check before a PR.',
  version: 7,
});

function answer(body: unknown) {
  vi.mocked(fetchWithAuth).mockImplementation(async () => new Response(JSON.stringify(body)));
}

describe('agent memory API client', () => {
  beforeEach(() => {
    vi.mocked(fetchWithAuth).mockReset();
  });

  it('sends only requests the server accepts', async () => {
    answer(memory);
    await getMemories(null);
    await getMemories('acme/app');
    await addMemory(null, 'Prefer uv.');
    await updateMemory(memory, 'Run make check.', 'acme/app');
    await restoreMemory(memory);
    await approveMemory(memory);
    await setMemoryEnabled('acme/app', false);
    await setNativeImport('acme/app', true);
    answer({ projects: [] });
    await getMemoryProjects();
    vi.mocked(fetchWithAuth).mockImplementation(async () => new Response(null, { status: 204 }));
    await deleteMemory(memory);
    await clearMemories(null);
    await clearMemories('acme/app');
    expectRequestsMatchContract();
  });

  it('reads a scope by its repository, and the user scope with no query', async () => {
    answer({ repo: null, enabled: true, memories: [], archived: [] });
    await getMemories(null);
    expect(lastCall().path).toBe('/v1/agent/memories');
    await getMemories('acme/app');
    expect(lastCall().path).toBe('/v1/agent/memories?repo=acme%2Fapp');
    expect(lastCall().init.cache).toBe('no-store');
  });

  it('sends the version the page read with every change, so a stale edit is refused', async () => {
    answer(memory);
    await updateMemory(memory, 'Run make check.', null);
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/memories/amem%2F1',
      init: { method: 'PATCH' },
      body: { content: 'Run make check.', repo: null, expected_version: 7 },
    });
    await restoreMemory(memory);
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/memories/amem%2F1/restore',
      body: { expected_version: 7 },
    });
    await approveMemory(memory);
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/memories/amem%2F1/approve',
      init: { method: 'POST' },
      body: { expected_version: 7 },
    });
    vi.mocked(fetchWithAuth).mockImplementation(async () => new Response(null, { status: 204 }));
    await deleteMemory(memory);
    expect(lastCall()).toMatchObject({
      init: { method: 'DELETE' },
      body: { expected_version: 7 },
    });
  });

  it('keeps why a text was refused, when adding a memory and when editing one', async () => {
    const error = { type: 'memory_invalid', reason: 'credential', message: 'No.' };
    vi.mocked(fetchWithAuth).mockImplementation(
      async () => new Response(JSON.stringify({ detail: { error } }), { status: 422 }),
    );
    const refused = { code: 'memory_invalid', details: { reason: 'credential' } };
    await expect(addMemory(null, 'Password: swordfish')).rejects.toMatchObject(refused);
    await expect(updateMemory(memory, 'Password: swordfish', null)).rejects.toMatchObject(refused);
  });

  it("switches a repository's note import with its own setting", async () => {
    answer({ repo: 'acme/app', enabled: true, native_import: false, memories: [], archived: [] });
    const scope = await setNativeImport('acme/app', false);
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/memories/settings/native-import',
      init: { method: 'PUT' },
      body: { repo: 'acme/app', enabled: false },
    });
    expect(scope.native_import).toBe(false);
  });

  it('clears one scope at a time', async () => {
    vi.mocked(fetchWithAuth).mockImplementation(async () => new Response(null, { status: 204 }));
    await clearMemories('acme/app');
    expect(lastCall()).toMatchObject({
      path: '/v1/agent/memories?repo=acme%2Fapp',
      init: { method: 'DELETE' },
    });
    expect(lastCall().init.body).toBeUndefined();
  });
});
