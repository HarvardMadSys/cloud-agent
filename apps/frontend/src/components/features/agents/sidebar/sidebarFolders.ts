import type { SidebarProject } from '../useAgentProjects';
import { newestFirst } from './sidebarSort';
import type { SidebarConversation } from './useConversationList';

/** Keep persisted empty projects and the selected repository in the folder tree. */
export function sidebarFolders(
  projects: SidebarProject[],
  added: string[],
  rows: SidebarConversation[],
  activeRepo: string | null,
) {
  const repos = new Map(projects.map((project) => [project.repo, project]));
  const add = (repo: string, task_count = 0, last_activity_at: string | null = null) => {
    if (!repos.has(repo)) repos.set(repo, { repo, task_count, active_count: 0, last_activity_at });
  };
  for (const repo of added) add(repo);
  for (const row of rows) add(row.job.repo, 1, row.lastActivityAt);
  if (activeRepo) add(activeRepo);
  return [...repos.values()].sort(
    (a, b) =>
      newestFirst(a.pinned_at, b.pinned_at) || newestFirst(a.last_activity_at, b.last_activity_at),
  );
}
