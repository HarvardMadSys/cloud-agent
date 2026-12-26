import type { Translator } from '@/lib/i18n/translate';
import { isNamedProject, isTemporaryWorkspace } from '@/lib/temporaryWorkspace';

/** The repo or Named Project name a folder row shows; the owner/repos are a tooltip. */
export function projectLabel(repo: string, t: Translator, projectName?: string | null): string {
  if (projectName) return projectName;
  if (isTemporaryWorkspace(repo)) return t('temporaryWorkspace.name');
  if (isNamedProject(repo)) return t('projects.unnamed');
  return repo.slice(repo.lastIndexOf('/') + 1) || repo;
}

/** A project's whole name, for a tooltip or a search result: `owner/name` or `Name (repos)`. */
export function projectTitle(
  repo: string,
  t: Translator,
  projectName?: string | null,
  repositories?: readonly { repo: string }[] | null,
): string {
  if (isTemporaryWorkspace(repo)) return t('temporaryWorkspace.name');
  if (isNamedProject(repo) || projectName) {
    const label = projectName || t('projects.unnamed');
    return repositories?.length
      ? `${label} (${repositories.map((item) => item.repo).join(', ')})`
      : label;
  }
  return repo;
}
