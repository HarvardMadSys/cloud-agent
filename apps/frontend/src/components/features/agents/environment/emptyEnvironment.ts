import type { EnvironmentConfig } from '@/lib/api/environments';

/** The longest environment name the service accepts. */
export const MAX_ENVIRONMENT_NAME = 80;

/** What was chosen for a new environment or a copy, or nothing once a newer list has it no more. */
export const stillOffered = (chosen: string, offered: (string | null | undefined)[]) =>
  offered.includes(chosen) ? chosen : '';

/** A null `repo` is the owner's global variables. */
export function emptyEnvironment(repo: string | null): EnvironmentConfig {
  return {
    id: null,
    repo,
    name: repo === null ? 'Global' : '',
    revision: 0,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
  };
}
