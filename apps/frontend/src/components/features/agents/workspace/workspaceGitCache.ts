import {
  getAgentJobGit,
  getAgentJobGitMetadata,
  listAgentJobGitChanges,
  type AgentGitWorkspaceApi,
  type AgentGitWorkspaceMetadataApi,
} from '@/lib/api/agents';

import { isTooLarge } from '../readFailures';
import type { AgentJob } from '../types';
import { fullViewStatus } from './workspaceGitMetadata';
import {
  announceWorkspaceGit,
  nextWorkspaceRead,
} from '@/components/features/agents/workspaceGitNews';

/** At the host's 2 MiB response cap, eight retained full views cost at most 16 MiB. */
const MAX_WORKSPACE_GIT_CACHE_ENTRIES = 8;

type GitTarget = Pick<AgentJob, 'id' | 'sandboxId' | 'threadId' | 'workspaceGitRevision'>;
type Reads<T> = Map<string, Promise<T>>;

interface FullRead {
  view: AgentGitWorkspaceApi;
  revision?: string | null;
  /** Its number, which a view taken from the cache keeps (`nextWorkspaceRead`). */
  read: number;
}

const fullViews: Reads<FullRead> = new Map();
/** The lists of changed files that a status read left out. */
const changeLists: Reads<AgentGitWorkspaceMetadataApi> = new Map();
/** The revisions of status reads that a refresh has answered for since. */
const refreshedSince = new Set<string>();

function workspaceScope(job: GitTarget): string {
  return job.sandboxId ?? job.threadId;
}

function cacheKey(job: GitTarget, revision = job.workspaceGitRevision): string | null {
  return revision ? `${workspaceScope(job)}\0${revision}` : null;
}

function touch<T>(reads: Reads<T>, key: string, value: Promise<T>): void {
  reads.delete(key);
  reads.set(key, value);
  while (reads.size > MAX_WORKSPACE_GIT_CACHE_ENTRIES) {
    const oldest = reads.keys().next().value as string | undefined;
    if (oldest === undefined) return;
    reads.delete(oldest);
  }
}

/**
 * One read per shared workspace revision. The promise is cached, so two Fork siblings that need it
 * together share the request. A rejection is evicted, except one for the answer's size, which the
 * same revision would get again.
 */
function readOnce<T extends { revision?: string | null }>(
  reads: Reads<T>,
  target: GitTarget,
  read: (jobId: string) => Promise<T>,
  { fresh = false }: { fresh?: boolean } = {},
): Promise<T> {
  const key = cacheKey(target);
  if (!key) {
    // The answer becomes the status, whose revision then asks for the same view.
    return read(target.id).then((result) => {
      const actualKey = cacheKey(target, result.revision ?? undefined);
      if (actualKey) touch(reads, actualKey, Promise.resolve(result));
      return result;
    });
  }
  const cached = fresh ? undefined : reads.get(key);
  if (cached) {
    touch(reads, key, cached);
    return cached;
  }

  const pending = read(target.id)
    .then((result) => {
      const actualKey = cacheKey(target, result.revision ?? undefined);
      if (actualKey && actualKey !== key && reads.get(key) === pending) {
        reads.delete(key);
        touch(reads, actualKey, Promise.resolve(result));
      }
      return result;
    })
    .catch((error: unknown) => {
      if (!isTooLarge(error) && reads.get(key) === pending) reads.delete(key);
      throw error;
    });
  touch(reads, key, pending);
  return pending;
}

async function readFull(jobId: string): Promise<FullRead> {
  const read = nextWorkspaceRead();
  const view = await getAgentJobGit(jobId);
  return { view, revision: view.revision, read };
}

async function targetForRefresh(job: GitTarget): Promise<{
  target: GitTarget;
  unavailable?: FullRead;
}> {
  const read = nextWorkspaceRead();
  const metadata = await getAgentJobGitMetadata(job.id);
  if (!metadata.available) {
    return {
      target: job,
      unavailable: {
        view: { ...metadata, repositories: undefined, patch: '', commits: [], left_out: [] },
        read,
      },
    };
  }
  return {
    target: { ...job, workspaceGitRevision: metadata.revision ?? undefined },
  };
}

async function refreshedView(job: GitTarget): Promise<FullRead> {
  const refreshed = await targetForRefresh(job);
  const full =
    refreshed.unavailable ??
    (await readOnce(fullViews, refreshed.target, readFull, { fresh: true }));
  const key = cacheKey(job);
  if (key) refreshedSince.add(key);
  return full;
}

/**
 * Load the full view, which becomes the conversation's Git status too, unless a later read has
 * answered. A refresh reads the workspace again, whatever the last read answered.
 */
export async function loadWorkspaceGit(
  job: GitTarget,
  { refresh = false }: { refresh?: boolean } = {},
): Promise<AgentGitWorkspaceApi> {
  const { view, read } = await (refresh ? refreshedView(job) : readOnce(fullViews, job, readFull));
  announceWorkspaceGit({
    threadId: job.threadId,
    found: { jobId: job.id, status: fullViewStatus(view), read },
  });
  return view;
}

/** Whether a full read is known to end in a 413, by a status read that no refresh has overtaken. */
export function knownTooLarge(job: GitTarget & Pick<AgentJob, 'workspaceGitTooLarge'>): boolean {
  const key = cacheKey(job);
  return Boolean(job.workspaceGitTooLarge) && !(key && refreshedSince.has(key));
}

/** Load every changed file, for a job whose status read left them out. */
export async function loadWorkspaceChanges(
  job: GitTarget,
): Promise<AgentGitWorkspaceMetadataApi['changes']> {
  const list = await readOnce(changeLists, job, async (jobId) => {
    const metadata = await listAgentJobGitChanges(jobId);
    // The status read found the workspace, so an empty list here would be wrong.
    if (!metadata.available) throw new Error('The workspace is not available');
    return metadata;
  });
  return list.changes;
}

/** Test and sign-out boundary; production invalidation is revision-keyed. */
export function clearWorkspaceGitCache(): void {
  fullViews.clear();
  changeLists.clear();
  refreshedSince.clear();
}
