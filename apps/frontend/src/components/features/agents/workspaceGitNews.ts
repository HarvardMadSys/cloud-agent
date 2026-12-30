// The page keeps one Git status of a conversation's workspace (`useTurnGitMetadata`), which every
// count of its changes is drawn from. Whatever else reads the workspace, or lets the owner change
// its files, tells that status here.

import type { AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';

interface WorkspaceGitNews {
  threadId: string;
  /** What a full read found; absent when the files may have changed and nothing has read them. */
  found?: { jobId: string; status: AgentGitWorkspaceMetadataApi; read: number };
}

let reads = 0;

/**
 * The number of a read of a workspace, taken as its request is sent. The answer to a later request
 * is the newer one, whichever of the two comes last.
 */
export function nextWorkspaceRead(): number {
  reads += 1;
  return reads;
}

const listeners = new Set<(news: WorkspaceGitNews) => void>();

export function announceWorkspaceGit(news: WorkspaceGitNews): void {
  for (const listener of [...listeners]) listener(news);
}

/** Files may have changed without a turn, by a command in a terminal. */
export function workspaceMayHaveChanged(threadId: string): void {
  announceWorkspaceGit({ threadId });
}

export function onWorkspaceGitNews(listener: (news: WorkspaceGitNews) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
