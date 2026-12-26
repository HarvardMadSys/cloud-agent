/**
 * Mount-path disambiguation and validation for multi-repository Named Projects,
 * mirroring `cloud_agent.domain.projects` on the control plane.
 */

export const MAX_REPOS_PER_PROJECT = 10;
export const MAX_MOUNT_PATH_CHARS = 140;
export const MOUNT_PATH_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$/;
const RESERVED_MOUNT_NAMES = new Set(['.', '..', '.git', 'uploads']);

export interface ProjectRepoDraft {
  repo: string;
  /** Optional custom mount alias; empty/undefined uses the auto-disambiguated default. */
  customMount?: string;
}

export interface ResolvedProjectMount {
  repo: string;
  mountPath: string;
  defaultMount: string;
  custom: boolean;
  invalidMount: boolean;
  duplicateMount: boolean;
}

function sanitizeSegment(raw: string): string {
  const cleaned = raw.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[^A-Za-z0-9]+/, '');
  return (cleaned || 'repo').slice(0, MAX_MOUNT_PATH_CHARS);
}

function splitOwnerRepo(repo: string): [string, string] {
  const slash = repo.indexOf('/');
  return slash < 0 ? ['', repo] : [repo.slice(0, slash), repo.slice(slash + 1)];
}

export function isValidMountPath(mountPath: string): boolean {
  const trimmed = mountPath.trim();
  if (!trimmed || trimmed.includes('/') || trimmed.includes('\\')) return false;
  if (RESERVED_MOUNT_NAMES.has(trimmed.toLowerCase())) return false;
  return MOUNT_PATH_PATTERN.test(trimmed);
}

/**
 * Compute `/workspace/<mountPath>` for every selected repository, automatically
 * disambiguating duplicate basenames to `owner__repo` and flagging invalid or
 * colliding custom aliases.
 */
export function resolveProjectMounts(entries: readonly ProjectRepoDraft[]): ResolvedProjectMount[] {
  const basenameCounts = new Map<string, number>();
  for (const entry of entries) {
    const [, base] = splitOwnerRepo(entry.repo);
    const key = sanitizeSegment(base).toLowerCase();
    basenameCounts.set(key, (basenameCounts.get(key) ?? 0) + 1);
  }

  const interim = entries.map((entry) => {
    const [owner, base] = splitOwnerRepo(entry.repo);
    const safeBase = sanitizeSegment(base);
    const colliding = (basenameCounts.get(safeBase.toLowerCase()) ?? 0) > 1;
    let defaultMount = colliding && owner ? sanitizeSegment(`${owner}__${base}`) : safeBase;
    if (RESERVED_MOUNT_NAMES.has(defaultMount.toLowerCase())) {
      defaultMount = sanitizeSegment(`repo_${defaultMount}`);
    }
    const rawCustom = entry.customMount?.trim() ?? '';
    const custom = rawCustom.length > 0 && rawCustom !== defaultMount;
    const mountPath = rawCustom.length > 0 ? rawCustom : defaultMount;
    return {
      repo: entry.repo,
      mountPath,
      defaultMount,
      custom,
      invalidMount: !isValidMountPath(mountPath),
    };
  });

  const mountCounts = new Map<string, number>();
  for (const item of interim) {
    const key = item.mountPath.toLowerCase();
    mountCounts.set(key, (mountCounts.get(key) ?? 0) + 1);
  }

  return interim.map((item) => ({
    ...item,
    duplicateMount: (mountCounts.get(item.mountPath.toLowerCase()) ?? 0) > 1,
  }));
}

export function defaultProjectName(
  resolved: readonly Pick<ResolvedProjectMount, 'mountPath'>[],
  existingNames: readonly string[] = [],
): string {
  const base =
    resolved
      .map((item) => item.mountPath)
      .filter(Boolean)
      .join(' + ')
      .slice(0, 80)
      .trim() || 'Project';
  const taken = new Set(existingNames.map((n) => n.trim().toLowerCase()));
  if (!taken.has(base.toLowerCase())) return base;
  for (let suffix = 2; suffix <= 99; suffix += 1) {
    const tag = ` (${suffix})`;
    const candidate = `${base.slice(0, 80 - tag.length).trimEnd()}${tag}`;
    if (!taken.has(candidate.toLowerCase())) return candidate;
  }
  return base;
}
