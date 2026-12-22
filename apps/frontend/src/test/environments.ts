import type { EnvironmentConfig, SavedEnvironment } from '@/lib/api/environments';

/** A saved environment that holds nothing yet. */
export function savedEnvironment(changes: Partial<SavedEnvironment> = {}): SavedEnvironment {
  return {
    id: 'env',
    repo: 'org/repo',
    name: 'Development',
    revision: 1,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
    ...changes,
  };
}

/** An owner's global variables, before any is saved. */
export function globalEnvironment(changes: Partial<EnvironmentConfig> = {}): EnvironmentConfig {
  return { ...savedEnvironment(), id: null, repo: null, name: 'Global', revision: 0, ...changes };
}
