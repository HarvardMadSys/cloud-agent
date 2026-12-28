import { EMPTY_VALUE } from './console';

/**
 * Where a chat works: in a repository, in a project of several, or in neither. The project is
 * missing from the answers of an API that is older than this page, during a deployment.
 */
interface Workplace {
  repo: string | null;
  project_name?: string | null;
  project_repositories?: string[];
}

/** The project's name, or the repository's own; the owner is the same for nearly every row. */
export function workplaceName({ repo, project_name }: Workplace): string {
  if (project_name) return project_name;
  // A temporary workspace has no repository.
  if (repo === null) return 'Scratch';
  return repo.split('/').pop() || repo;
}

/** The repository in full, or the project with its repositories. */
export function workplaceTitle({ repo, project_name, project_repositories }: Workplace): string {
  if (!project_name) return repo ?? 'Scratch';
  return `Project ${project_name}: ${(project_repositories ?? []).join(', ')}`;
}

/** The value of a **Repository** fact. */
export function WorkplaceFact({ of }: { of: Workplace }) {
  if (of.repo === null && !of.project_name)
    return <span className={EMPTY_VALUE}>None (Scratch)</span>;
  return <>{workplaceTitle(of)}</>;
}
