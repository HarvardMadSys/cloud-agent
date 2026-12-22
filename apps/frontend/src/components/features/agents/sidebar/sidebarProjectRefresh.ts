import type { AgentProjectApi } from '@/lib/api/agents';

type Project = Omit<AgentProjectApi, 'repo'> & { repo: string };
interface ProjectRefresh {
  refresh: number;
  activityMoved: number;
  refreshKey?: string;
  managedRefresh: boolean;
  retryKey?: number;
}
interface Held extends ProjectRefresh {
  token: string;
  membership: string | null;
  observedRefresh: number;
  observedReorder: number;
}

/** One grouped project snapshot decides which retained folder pages are stale. */
export function createProjectRefreshTracker() {
  const held = new Map<string, Held>();
  let snapshot: readonly Project[] | null = null;
  let projects = new Map<string, Project>();
  let refresh = 0;
  let reorder = 0;
  let retryKey = 0;
  function update(repo: string) {
    const project = projects.get(repo);
    const token = project?.refresh_token ?? 'empty';
    const membership = project ? (project.membership_token ?? null) : 'empty';
    const next = held.get(repo) ?? {
      token,
      membership,
      refresh,
      activityMoved: reorder,
      refreshKey: token,
      managedRefresh: true,
      observedRefresh: refresh,
      observedReorder: reorder,
    };
    if (next.token !== token) {
      // Owner pushes do not identify repo moves: the grouped membership fingerprint must prove that
      // a first-page activity merge is safe.
      const activityOnly =
        membership !== null &&
        next.membership === membership &&
        next.observedRefresh === refresh &&
        next.observedReorder !== reorder;
      if (activityOnly) next.activityMoved = reorder;
      else {
        next.refresh = refresh;
        next.refreshKey = token;
      }
      next.token = token;
    }
    next.membership = membership;
    next.observedRefresh = refresh;
    next.observedReorder = reorder;
    held.set(repo, next);
    return next;
  }
  return {
    observe(next: readonly Project[], full: number, activity: number) {
      refresh = full;
      reorder = activity;
      if (next === snapshot) return;
      snapshot = next;
      retryKey += 1;
      projects = new Map(next.map((project) => [project.repo, project]));
      for (const repo of new Set([...held.keys(), ...projects.keys()])) update(repo);
    },
    forRepo(repo: string): ProjectRefresh {
      return { ...(held.get(repo) ?? update(repo)), retryKey };
    },
  };
}
