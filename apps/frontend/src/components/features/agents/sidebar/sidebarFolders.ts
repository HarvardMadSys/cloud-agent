import { isNamedProject } from '@/lib/temporaryWorkspace';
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
  const add = (
    repo: string,
    task_count = 0,
    last_activity_at: string | null = null,
    extra?: Partial<SidebarProject>,
  ) => {
    if (!repos.has(repo)) {
      repos.set(repo, { repo, task_count, active_count: 0, last_activity_at, ...extra });
    }
  };
  for (const repo of added) {
    // Active Named Projects are always returned by `/v1/agent/projects`, so a `:project:*` entry
    // missing from `projects` was deleted and should not resurrect an empty ghost folder.
    if (!isNamedProject(repo)) add(repo);
  }
  for (const row of rows) {
    add(row.job.repo, 1, row.lastActivityAt, {
      ...(row.job.projectId ? { project_id: row.job.projectId } : {}),
      ...(row.job.projectName ? { project_name: row.job.projectName } : {}),
    });
  }
  if (activeRepo && !isNamedProject(activeRepo)) add(activeRepo);
  return [...repos.values()].sort(
    (a, b) =>
      newestFirst(a.pinned_at, b.pinned_at) || newestFirst(a.last_activity_at, b.last_activity_at),
  );
}
