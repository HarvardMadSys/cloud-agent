import { accountSetting } from '@/lib/storedSetting';

export interface SidebarPreferences {
  group: 'project' | 'flat';
  order: 'manual' | 'updated';
  manualInitialized: boolean;
  projects: string[];
  addedProjects: string[];
  tasks: Record<string, string[]>;
  expanded: Record<string, boolean>;
  /** The tasks whose forks are folded away; every other task's show. */
  foldedForks: string[];
}
export const DEFAULT_PREFERENCES: SidebarPreferences = {
  group: 'project',
  order: 'updated',
  manualInitialized: false,
  projects: [],
  addedProjects: [],
  tasks: {},
  expanded: {},
  foldedForks: [],
};
const strings = (value: unknown): string[] =>
  Array.isArray(value) ? [...new Set(value.filter((v): v is string => typeof v === 'string'))] : [];
export function parseSidebarPreferences(saved: string | null): SidebarPreferences {
  try {
    const value = JSON.parse(saved ?? 'null');
    if (!value || typeof value !== 'object' || Array.isArray(value)) return DEFAULT_PREFERENCES;
    const manualInitialized = value.manualInitialized === true || value.order === 'manual';
    return {
      group: value.group === 'flat' ? 'flat' : 'project',
      order: value.order === 'manual' ? 'manual' : 'updated',
      manualInitialized,
      projects: strings(value.projects),
      addedProjects: strings(value.addedProjects),
      tasks: Object.fromEntries(
        Object.entries(value.tasks ?? {}).map(([key, list]) => [key, strings(list)]),
      ),
      expanded: Object.fromEntries(
        Object.entries(value.expanded ?? {}).filter(([, v]) => typeof v === 'boolean'),
      ) as Record<string, boolean>,
      foldedForks: strings(value.foldedForks),
    };
  } catch {
    return DEFAULT_PREFERENCES;
  }
}
export const { storageKey: sidebarPreferencesKey, useSetting: useSidebarPreferences } =
  accountSetting('agents.sidebar.navigation.', parseSidebarPreferences, JSON.stringify);
/** Keep remembered order stable as new rows appear; unknown rows append. */
export function manualOrder<T>(items: T[], saved: string[], key: (item: T) => string): T[] {
  const ranks = new Map(saved.map((id, index) => [id, index]));
  return [...items].sort(
    (a, b) => (ranks.get(key(a)) ?? Infinity) - (ranks.get(key(b)) ?? Infinity),
  );
}
