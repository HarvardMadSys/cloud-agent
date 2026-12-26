import { namedProjectId, namedProjectKey } from '@/lib/temporaryWorkspace';
import { fetchWithAuth } from './client';
import type { ApiSchemas } from './generated';
import { recordNamedMemoryProject } from './memoryProjectLabels';
import {
  getJson,
  jsonOrThrowKeeping,
  jsonRequest,
  requestJson,
  requestOk,
  withQuery,
} from './request';
import type { Sent } from './sent';

const MEMORIES = '/v1/agent/memories';

/**
 * `native` `origin`: imported from the notes an agent's own CLI kept in a chat's sandbox.
 * The server omits `project_id` unless the memory belongs to a Named Project.
 */
export type AgentMemory = Sent<Omit<ApiSchemas['AgentMemoryView'], 'project_id'>> &
  Pick<ApiSchemas['AgentMemoryView'], 'project_id'>;

/**
 * The user's (`repo` null), one repository's, or one Named Project's (`:project:<id>`).
 * `native_import` is never on for the user's scope; `pending` waits for approval.
 */
export type AgentMemoryScope = Sent<
  Omit<ApiSchemas['AgentMemoryScopeView'], 'project_id' | 'memories' | 'pending' | 'archived'>
> &
  Pick<ApiSchemas['AgentMemoryScopeView'], 'project_id'> & {
    memories: AgentMemory[];
    pending: AgentMemory[];
    archived: AgentMemory[];
  };

function queryScopeTarget(scope: string | null): { repo: string | null } | { project_id: string } {
  const projectId = namedProjectId(scope);
  return projectId ? { project_id: projectId } : { repo: scope };
}

function bodyScopeTarget(scope: string | null): { repo: string | null; project_id?: string } {
  const projectId = namedProjectId(scope);
  return projectId ? { repo: null, project_id: projectId } : { repo: scope };
}

export async function getMemories(
  repo: string | null,
  signal?: AbortSignal,
  archiveCursor?: string,
): Promise<AgentMemoryScope> {
  return getJson(
    withQuery(MEMORIES, { ...queryScopeTarget(repo), archive_cursor: archiveCursor }),
    signal,
  );
}

/** Send a memory's text; a refusal of it keeps why (`length`, `credential` or `temporary`). */
async function sendContent(path: string, init: RequestInit): Promise<AgentMemory> {
  return jsonOrThrowKeeping<AgentMemory, { detail?: { error?: { reason?: unknown } } }>(
    await fetchWithAuth(path, init),
    (body) => {
      const reason = body?.detail?.error?.reason;
      return typeof reason === 'string' ? { reason } : undefined;
    },
  );
}

export async function addMemory(
  repo: string | null,
  content: string,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  return sendContent(MEMORIES, jsonRequest('POST', { ...bodyScopeTarget(repo), content }, signal));
}

export async function updateMemory(
  memory: AgentMemory,
  content: string,
  repo: string | null,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  return sendContent(
    `${MEMORIES}/${encodeURIComponent(memory.id)}`,
    jsonRequest(
      'PATCH',
      { content, ...bodyScopeTarget(repo), expected_version: memory.version },
      signal,
    ),
  );
}

export async function deleteMemory(memory: AgentMemory, signal?: AbortSignal): Promise<void> {
  await requestOk(
    `${MEMORIES}/${encodeURIComponent(memory.id)}`,
    jsonRequest('DELETE', { expected_version: memory.version }, signal),
  );
}

export async function restoreMemory(
  memory: AgentMemory,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  return requestJson(
    `${MEMORIES}/${encodeURIComponent(memory.id)}/restore`,
    jsonRequest('POST', { expected_version: memory.version }, signal),
  );
}

export async function approveMemory(
  memory: AgentMemory,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  return requestJson(
    `${MEMORIES}/${encodeURIComponent(memory.id)}/approve`,
    jsonRequest('POST', { expected_version: memory.version }, signal),
  );
}

export async function clearMemories(repo: string | null, signal?: AbortSignal): Promise<void> {
  await requestOk(withQuery(MEMORIES, queryScopeTarget(repo)), {
    method: 'DELETE',
    signal,
  });
}

export async function setMemoryEnabled(
  repo: string | null,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  return requestJson(
    `${MEMORIES}/settings`,
    jsonRequest('PUT', { ...bodyScopeTarget(repo), enabled }, signal),
  );
}

export async function setNativeImport(
  repo: string,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  return requestJson(
    `${MEMORIES}/settings/native-import`,
    jsonRequest('PUT', { ...bodyScopeTarget(repo), enabled }, signal),
  );
}

export async function getMemoryProjects(signal?: AbortSignal): Promise<string[]> {
  const res = await getJson<{
    projects: string[];
    named_projects?: { id: string; name: string }[];
  }>(`${MEMORIES}/projects`, signal);
  const namedKeys: string[] = [];
  for (const item of res.named_projects ?? []) {
    const key = namedProjectKey(item.id);
    recordNamedMemoryProject(key, item.name);
    namedKeys.push(key);
  }
  return [...namedKeys, ...res.projects];
}
