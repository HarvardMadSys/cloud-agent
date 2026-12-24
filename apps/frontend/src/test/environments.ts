import type {
  EnvironmentRun,
  EnvironmentSnapshotSummary,
  GlobalEnvironment,
  listEnvironments,
  ListedEnvironment,
  SavedEnvironment,
} from '@/lib/api/environments';

type SavedVariable = SavedEnvironment['variables'][number];

/** A saved variable that is not a Secret. */
export function savedVariable(changes: Partial<SavedVariable> = {}): SavedVariable {
  return {
    name: 'NAME',
    secret: false,
    phase: 'both',
    value: 'value',
    is_set: true,
    updated_at: '2026-01-01T00:00:00Z',
    ...changes,
  };
}

/** A saved environment that holds nothing yet, as the list shows it. */
export function savedEnvironment(changes: Partial<ListedEnvironment> = {}): ListedEnvironment {
  return {
    id: 'env',
    repo: 'org/repo',
    name: 'Development',
    team: null,
    can_edit: true,
    revision: 1,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
    archived: false,
    updated_at: '2026-01-01T00:00:00Z',
    is_default: false,
    default_revision: 0,
    latest_test: null,
    snapshot: null,
    ...changes,
  };
}

/** An owner's global variables, before any is saved. */
export function globalEnvironment(changes: Partial<GlobalEnvironment> = {}): GlobalEnvironment {
  return {
    id: null,
    repo: null,
    name: 'Global',
    revision: 0,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
    ...changes,
  };
}

/** What listing environments answers: none of a repository's, and `globals`. */
export function environmentList(
  globals: GlobalEnvironment = globalEnvironment(),
  environments: ListedEnvironment[] = [],
): Awaited<ReturnType<typeof listEnvironments>> {
  return { environments, globals, snapshots_enabled: false };
}

/** An environment's latest test, which passed. */
export function latestTest(
  changes: Partial<NonNullable<ListedEnvironment['latest_test']>> = {},
): NonNullable<ListedEnvironment['latest_test']> {
  return {
    id: 'run',
    state: 'succeeded',
    image_digest: null,
    base_sha: 'a'.repeat(40),
    finished_at: null,
    revision: 1,
    global_revision: 0,
    ...changes,
  };
}

/** An installation snapshot that is ready. */
export function snapshotSummary(
  changes: Partial<EnvironmentSnapshotSummary> = {},
): EnvironmentSnapshotSummary {
  return {
    id: 'snapshot',
    state: 'ready',
    created_at: '2026-01-01T00:00:00Z',
    ready_at: null,
    last_used_at: null,
    size_bytes: null,
    detail: null,
    ...changes,
  };
}

/** A queued test of the environment `env`. */
export function environmentRun(changes: Partial<EnvironmentRun> = {}): EnvironmentRun {
  return {
    id: 'run',
    user_id: 'user',
    repo: 'org/repo',
    base_sha: 'a'.repeat(40),
    binding_id: 'binding',
    execution_profile: 'trusted-v1',
    state: 'queued',
    host: null,
    lease_generation: 0,
    lease_expires_at: null,
    cleanup_complete: false,
    cancel_requested: false,
    image_digest: null,
    steps: [],
    detail: null,
    created_at: '2026-01-01T00:00:00Z',
    started_at: null,
    updated_at: '2026-01-01T00:00:00Z',
    finished_at: null,
    purpose: 'test',
    snapshot_id: null,
    ...changes,
  };
}
