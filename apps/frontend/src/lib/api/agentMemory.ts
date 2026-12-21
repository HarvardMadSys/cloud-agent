import { config } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';
import { expectOk, jsonRequest } from './request';

const MEMORIES = '/v1/agent/memories';

/** One lasting rule agents follow. `repo` is null for every project. */
export interface AgentMemory {
  id: string;
  repo: string | null;
  content: string;
  description: string;
  /** `pending`: imported from a sandbox note, waiting for the owner's approval. */
  status: 'active' | 'archived' | 'pending';
  /**
   * `agent`: an agent saved it during a task. `manual`: the owner wrote or
   * edited it. `native`: imported from the notes an agent's own CLI kept in a
   * chat's sandbox.
   */
  origin: 'agent' | 'manual' | 'native';
  source_job_ids: string[];
  version: number;
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  archived_at: string | null;
}

/** The memories of one scope: the user (`repo` null) or one repository. */
export interface AgentMemoryScope {
  repo: string | null;
  enabled: boolean;
  /**
   * Whether the repository's memory takes the notes Claude Code keeps in its
   * chats' sandboxes: on until the owner turns it off, and never on for the
   * user. Absent from an older API, which imports none.
   */
  native_import?: boolean;
  memories: AgentMemory[];
  /**
   * Imported memories that wait for the owner's approval; no task sees them
   * until then. Absent from an older API.
   */
  pending?: AgentMemory[];
  archived: AgentMemory[];
  archived_next_cursor?: string | null;
}

function scopeQuery(repo: string | null): string {
  return repo ? `?${new URLSearchParams({ repo })}` : '';
}

export async function getMemories(
  repo: string | null,
  signal?: AbortSignal,
  archiveCursor?: string,
): Promise<AgentMemoryScope> {
  const query = new URLSearchParams();
  if (repo) query.set('repo', repo);
  if (archiveCursor) query.set('archive_cursor', archiveCursor);
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}${query.size ? `?${query}` : ''}`,
    {
      signal,
      cache: 'no-store',
    },
  );
  return jsonOrThrow<AgentMemoryScope>(response);
}

export async function addMemory(
  repo: string | null,
  content: string,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  const response = await fetchWithAuth(
    config.apiBase,
    MEMORIES,
    jsonRequest('POST', { repo, content }, signal),
  );
  return jsonOrThrow<AgentMemory>(response);
}

export async function updateMemory(
  memory: AgentMemory,
  content: string,
  repo: string | null,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/${encodeURIComponent(memory.id)}`,
    jsonRequest('PATCH', { content, repo, expected_version: memory.version }, signal),
  );
  return jsonOrThrow<AgentMemory>(response);
}

export async function deleteMemory(memory: AgentMemory, signal?: AbortSignal): Promise<void> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/${encodeURIComponent(memory.id)}`,
    jsonRequest('DELETE', { expected_version: memory.version }, signal),
  );
  await expectOk(response);
}

export async function restoreMemory(
  memory: AgentMemory,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/${encodeURIComponent(memory.id)}/restore`,
    jsonRequest('POST', { expected_version: memory.version }, signal),
  );
  return jsonOrThrow<AgentMemory>(response);
}

/** Approve an imported memory: tasks receive it from then on. */
export async function approveMemory(
  memory: AgentMemory,
  signal?: AbortSignal,
): Promise<AgentMemory> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/${encodeURIComponent(memory.id)}/approve`,
    jsonRequest('POST', { expected_version: memory.version }, signal),
  );
  return jsonOrThrow<AgentMemory>(response);
}

export async function clearMemories(repo: string | null, signal?: AbortSignal): Promise<void> {
  const response = await fetchWithAuth(config.apiBase, `${MEMORIES}${scopeQuery(repo)}`, {
    method: 'DELETE',
    signal,
  });
  await expectOk(response);
}

export async function setMemoryEnabled(
  repo: string | null,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/settings`,
    jsonRequest('PUT', { repo, enabled }, signal),
  );
  return jsonOrThrow<AgentMemoryScope>(response);
}

/** Import the notes Claude Code keeps in this repository's chats, or stop. */
export async function setNativeImport(
  repo: string,
  enabled: boolean,
  signal?: AbortSignal,
): Promise<AgentMemoryScope> {
  const response = await fetchWithAuth(
    config.apiBase,
    `${MEMORIES}/settings/native-import`,
    jsonRequest('PUT', { repo, enabled }, signal),
  );
  return jsonOrThrow<AgentMemoryScope>(response);
}

/** Repositories the owner worked in or keeps memories for. */
export async function getMemoryProjects(signal?: AbortSignal): Promise<string[]> {
  const response = await fetchWithAuth(config.apiBase, `${MEMORIES}/projects`, {
    signal,
    cache: 'no-store',
  });
  return (await jsonOrThrow<{ projects: string[] }>(response)).projects;
}
