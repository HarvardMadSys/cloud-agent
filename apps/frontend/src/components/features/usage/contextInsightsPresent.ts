// How the Context insights' heatmap, project filter and composition read. Days are UTC days. When a
// range has more weeks than fit, a window of them is drawn.

import type {
  ContextActivityDay,
  ContextComposition,
  ContextInsightsFilters,
  ContextProject,
  RecordedCategory,
} from '@/lib/api/ownerUsage';

const DAY_MS = 86_400_000;

/** Weeks one heatmap view draws before it pages. */
export const HEATMAP_WEEKS = 26;

export interface HeatmapCell {
  /** `YYYY-MM-DD`, a UTC day. */
  day: string;
  /** False for the days of a first or last week that fall outside the range. */
  inRange: boolean;
  activity: ContextActivityDay | null;
  /** 0 for no turns, then 1–4 by turns against the busiest day of the range. */
  level: number;
}

export interface HeatmapWeek {
  /** The week's Monday. */
  start: string;
  cells: HeatmapCell[];
}

function utcDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

function dayMs(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

/** 1–4 by share of the busiest day; any turn at all is at least 1. */
export function activityLevel(turns: number, busiest: number): number {
  if (turns <= 0 || busiest <= 0) return 0;
  return Math.min(4, Math.max(1, Math.ceil((turns / busiest) * 4)));
}

/** Every week, Monday to Sunday, that holds a day of `[since, until)`. */
export function heatmapWeeks(
  since: string,
  until: string,
  activity: ContextActivityDay[],
): HeatmapWeek[] {
  const first = dayMs(utcDay(Date.parse(since)));
  const last = dayMs(utcDay(Date.parse(until) - 1));
  if (!Number.isFinite(first) || !Number.isFinite(last) || last < first) return [];
  const byDay = new Map(activity.map((entry) => [entry.day, entry]));
  const busiest = Math.max(0, ...activity.map((entry) => entry.turns));
  // getUTCDay: Sunday 0. Weeks start on Monday, as the server's ISO weeks do.
  const monday = first - ((new Date(first).getUTCDay() + 6) % 7) * DAY_MS;
  const weeks: HeatmapWeek[] = [];
  for (let start = monday; start <= last; start += 7 * DAY_MS) {
    const cells: HeatmapCell[] = [];
    for (let offset = 0; offset < 7; offset += 1) {
      const ms = start + offset * DAY_MS;
      const day = utcDay(ms);
      const entry = byDay.get(day) ?? null;
      cells.push({
        day,
        inRange: ms >= first && ms <= last,
        activity: entry,
        level: entry ? activityLevel(entry.turns, busiest) : 0,
      });
    }
    weeks.push({ start: utcDay(start), cells });
  }
  return weeks;
}

/** The weeks one view draws: the latest by default, `page` windows earlier. */
export function heatmapWindow(
  weeks: HeatmapWeek[],
  page: number,
): { weeks: HeatmapWeek[]; page: number; pages: number; partial: boolean } {
  const pages = Math.max(1, Math.ceil(weeks.length / HEATMAP_WEEKS));
  const clamped = Math.min(Math.max(0, page), pages - 1);
  const end = weeks.length - clamped * HEATMAP_WEEKS;
  return {
    weeks: weeks.slice(Math.max(0, end - HEATMAP_WEEKS), end),
    page: clamped,
    pages,
    partial: pages > 1,
  };
}

/** The project filter as one select value: all, one repository, one named project, or neither. */
type ProjectChoice = '' | 'temporary' | `repo:${string}` | `project:${string}`;
type ProjectFilters = Pick<ContextInsightsFilters, 'repo' | 'temporary' | 'project'>;

export function projectChoice(filters: ProjectFilters): ProjectChoice {
  if (filters.repo) return `repo:${filters.repo}`;
  if (filters.project) return `project:${filters.project.id}`;
  return filters.temporary ? 'temporary' : '';
}

/** The filters that select one row of the projects; none selects them all. */
export function projectFilters(project?: ContextProject): ProjectFilters {
  const named = project?.project_id
    ? { id: project.project_id, name: project.project_name ?? '' }
    : null;
  const repo = project?.repo ?? null;
  return { repo, project: named, temporary: Boolean(project) && !repo && !named };
}

/** What a project is called: null for the temporary workspaces. */
export function projectName(project: ContextProject): string | null {
  return project.repo ?? project.project_name;
}

/** Repositories and named projects by name, then the temporary workspaces as their own bucket. */
export function orderedProjects(projects: ContextProject[]): ContextProject[] {
  return [
    ...projects
      .filter((project) => projectName(project) !== null)
      .sort((a, b) => (projectName(a) ?? '').localeCompare(projectName(b) ?? '')),
    ...projects.filter((project) => projectName(project) === null),
  ];
}

export interface CompositionSlice {
  key: RecordedCategory;
  tokens: number;
  share: number;
}

export function recordedSlices(composition: ContextComposition): CompositionSlice[] {
  const kept = composition.recorded.categories.filter((part) => part.tokens > 0);
  const total = kept.reduce((sum, part) => sum + part.tokens, 0);
  return kept.map((part) => ({ ...part, share: total > 0 ? part.tokens / total : 0 }));
}

export function hasFilters(filters: ContextInsightsFilters): boolean {
  return Boolean(
    filters.q.trim() || filters.repo || filters.temporary || filters.project || filters.day,
  );
}

export const NO_FILTERS: ContextInsightsFilters = {
  q: '',
  repo: null,
  temporary: false,
  project: null,
  day: null,
};
