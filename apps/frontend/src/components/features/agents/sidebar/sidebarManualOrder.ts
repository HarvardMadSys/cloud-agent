import { moveBefore, type SidebarPreferences } from './sidebarPreferences';
import { byPinnedThenRecent } from './sidebarSort';
import type { SidebarConversation } from './useConversationList';

/**
 * Move `source` just before `target` among a group's peers, or just after it
 * when `after` is set. The peers come back unchanged when the two are the same
 * or either is missing.
 */
export function moveBeside(
  ids: string[],
  source: string,
  target: string,
  after: boolean,
): string[] {
  let next = moveBefore(ids, source, target);
  if (after && source !== target && ids.includes(source) && ids.includes(target)) {
    next = ids.filter((id) => id !== source);
    next.splice(next.indexOf(target) + 1, 0, source);
  }
  return next;
}

/**
 * Save a group's new order. `projects` replaces the project order. A task
 * group's saved list keeps the rows that are not among the peers in their
 * places. The peers, in their new order, fill the places peers held in it,
 * and any left over join its end.
 */
export function withGroupOrder(
  old: SidebarPreferences,
  group: string,
  ids: string[],
  next: string[],
): SidebarPreferences {
  if (group === 'projects') return { ...old, projects: next };
  const saved = old.tasks[group] ?? ids;
  const peers = new Set(ids);
  let index = 0;
  const merged = saved.map((id) => (peers.has(id) ? next[index++] : id));
  merged.push(...next.slice(index));
  return { ...old, tasks: { ...old.tasks, [group]: merged } };
}

/**
 * Once the order has been manual, a row seen for the first time joins the end
 * of its groups: `pinned`, or `flat` and its project's.
 */
export function withNewTasks(
  old: SidebarPreferences,
  rows: SidebarConversation[],
): SidebarPreferences {
  if (!old.manualInitialized && old.order !== 'manual') return old;
  const tasks = { ...old.tasks };
  let changed = false;
  for (const row of rows)
    for (const group of row.job.pinnedAt ? ['pinned'] : ['flat', `repo:${row.job.repo}`]) {
      const ids = tasks[group] ?? [];
      if (!ids.includes(row.key)) {
        tasks[group] = [...ids, row.key];
        changed = true;
      }
    }
  return changed ? { ...old, tasks } : old;
}

/** Once the order has been manual, a project seen for the first time joins the end. */
export function withNewProjects(
  old: SidebarPreferences,
  baseFolders: { repo: string }[],
): SidebarPreferences {
  if (!old.manualInitialized && old.order !== 'manual') return old;
  const added = baseFolders.map((p) => p.repo).filter((repo) => !old.projects.includes(repo));
  return added.length ? { ...old, projects: [...old.projects, ...added] } : old;
}

/**
 * Apply a choice from the view menu. The first switch to manual order starts
 * from the order shown: pinned rows by pin, the other rows by activity, and the
 * projects as listed.
 */
export function withViewOption(
  old: SidebarPreferences,
  field: 'group' | 'order',
  value: string,
  knownRows: Map<string, SidebarConversation>,
  baseFolders: { repo: string }[],
): SidebarPreferences {
  if (field !== 'order' || value !== 'manual' || old.manualInitialized)
    return { ...old, [field]: value };
  const rows = [...knownRows.values()].sort(byPinnedThenRecent);
  const tasks: Record<string, string[]> = {
    flat: rows.filter((row) => !row.job.pinnedAt).map((row) => row.key),
    pinned: rows.filter((row) => row.job.pinnedAt).map((row) => row.key),
  };
  for (const row of rows)
    if (!row.job.pinnedAt) (tasks[`repo:${row.job.repo}`] ??= []).push(row.key);
  return {
    ...old,
    order: 'manual',
    manualInitialized: true,
    projects: baseFolders.map((p) => p.repo),
    tasks,
  };
}
