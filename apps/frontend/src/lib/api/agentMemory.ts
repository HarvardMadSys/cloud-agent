import { fetchWithAuth } from './client';
import {
  getJson,
  jsonOrThrowKeeping,
  jsonRequest,
  requestJson,
  requestOk,
  withQuery,
} from './request';

const MEMORIES = '/v1/agent/memories';

export interface AgentMemory {
  id: string;
  repo: string | null;
  content: string;
  /** `native`: imported from the notes an agent's own CLI kept in a chat's sandbox. */
  origin: 'agent' | 'manual' | 'native';
  version: number;
  last_used_at: string | null;
}

/** The user's (`repo` null) or one repository's. */
export interface AgentMemoryScope {
  repo: string | null;
  enabled: boolean;
  /** Whether the notes Claude Code keeps are imported; never for the user's scope. */
  native_import?: boolean;
  memories: AgentMemory[];
  /** Imported memories that no task sees until the owner approves them. */
  pending?: AgentMemory[];
  archived: AgentMemory[];
  archived_next_cursor?: string | null;
}

export async function getMemories(
  repo: string | null,
  signal?: AbortSignal,
  archiveCursor?: string,
): Promise<AgentMemoryScope> {
  return getJson(withQuery(MEMORIES, { repo, archive_cursor: archiveCursor }), signal);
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
  return sendContent(MEMORIES, jsonRequest('POST', { repo, content }, signal));
}

export async function updateMemory(
  memory: AgentMemory,
  content: string,
  repo: string | null,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  return sendContent(
    `${MEMORIES}/${encodeURIComponent(memory.id)}`,
    jsonRequest('PATCH', { content, repo, expected_version: memory.version }, signal),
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
  await requestOk(withQuery(MEMORIES, { repo }), {
    method: 'DELETE',
    signal,
  });
}

export async function setMemoryEnabled(
  repo: string | null,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  return requestJson(`${MEMORIES}/settings`, jsonRequest('PUT', { repo, enabled }, signal));
}

export async function setNativeImport(
  repo: string,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  return requestJson(
    `${MEMORIES}/settings/native-import`,
    jsonRequest('PUT', { repo, enabled }, signal),
  );
}

export async function getMemoryProjects(signal?: AbortSignal): Promise<string[]> {
  return (await getJson<{ projects: string[] }>(`${MEMORIES}/projects`, signal)).projects;
}
