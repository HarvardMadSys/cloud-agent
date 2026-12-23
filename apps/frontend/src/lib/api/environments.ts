import { fetchWithAuth, jsonOrThrow } from './client';

export type EnvironmentPhase = 'setup' | 'runtime' | 'both';
export interface EnvironmentVariable {
  name: string;
  secret: boolean;
  phase: EnvironmentPhase;
  value: string | null;
  source?: 'global' | 'environment';
}
export interface VariableEdit extends Omit<EnvironmentVariable, 'value'> {
  operation: 'keep' | 'replace' | 'remove';
  value?: string | null;
  original_name?: string;
  /** The saved type, so that returning to it with nothing typed keeps the saved value. */
  original_secret?: boolean;
  /** A Secret's is never known here. */
  original_value?: string;
}
/**
 * Leaves out what a save would be refused for: removing a row that was never saved, and removing a
 * saved name that was added again.
 */
function variableEditPayload(variables: VariableEdit[]) {
  const live = new Set(variables.filter((v) => v.operation !== 'remove').map((v) => v.name));
  return variables
    .filter((v) => v.operation !== 'remove' || (v.original_name && !live.has(v.name)))
    .map((v) => ({
      name: v.name,
      secret: v.secret,
      phase: v.phase,
      operation: v.operation,
      ...(v.operation === 'replace' ? { value: v.value ?? '' } : {}),
    }));
}
export interface EnvironmentAction {
  id: string;
  name: string;
  command: string;
  cwd: string;
}
export interface EnvironmentStep {
  phase: string;
  state: string;
  output: string;
  exit_code?: number | null;
  duration_seconds?: number;
  detail?: string;
  /** False when the step was satisfied without running, as from a snapshot. */
  ran?: boolean;
  snapshot_id?: string;
}
export interface EnvironmentSnapshotSummary {
  state: 'queued' | 'building' | 'ready' | 'failed';
  ready_at?: string | null;
  detail?: string | null;
}
export interface EnvironmentRun {
  id: string;
  state: string;
  steps: EnvironmentStep[];
  detail?: string;
  base_sha: string;
  cleanup_complete?: boolean;
  host?: string | null;
}
export interface EnvironmentTeam {
  id: string;
  name: string;
}
export interface EnvironmentConfig {
  /** Null until first saved. */
  id: string | null;
  name: string;
  repo: string | null;
  revision: number;
  variables: EnvironmentVariable[];
  setup_script: string;
  start_script: string;
  verify_script: string;
  /** Runs instead of the setup script when a workspace starts from a snapshot. */
  update_script?: string;
  actions: EnvironmentAction[];
  is_default?: boolean;
  snapshot?: EnvironmentSnapshotSummary | null;
  default_revision?: number;
  latest_test?: { id: string; state: string; revision: number; global_revision: number } | null;
  /** On version history entries. */
  created_at?: string;
  /** The team whose environment this is; null or absent for your own. */
  team?: EnvironmentTeam | null;
  can_edit?: boolean;
}
export type SavedEnvironment = EnvironmentConfig & { id: string };
export interface EnvironmentBinding {
  binding_id: string | null;
  environment_id?: string | null;
  environment_name?: string | null;
  team?: EnvironmentTeam | null;
  revision?: number;
  required?: boolean;
  environment_archived?: boolean;
  has_new_version?: boolean;
  runtime_revision?: number;
  runtime_variables?: EnvironmentVariable[] | null;
  variables: EnvironmentVariable[];
  setup_script: string;
  start_script: string;
  actions: EnvironmentAction[];
  /** Without their output. */
  action_runs?: ActionRun[];
  steps: EnvironmentStep[];
}
export interface ActionRun {
  id: string;
  action_id?: string;
  state: string;
  output: string;
}
async function call<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetchWithAuth(`/v1/agent/${path}`, {
    method,
    signal,
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json', ...(key ? { 'Idempotency-Key': key } : {}) },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  if (response.status === 204) return undefined as T;
  return jsonOrThrow<T>(response);
}
export const listEnvironments = (repo?: string) =>
  call<{
    environments: SavedEnvironment[];
    globals: EnvironmentConfig;
    snapshots_enabled?: boolean;
  }>(`environments${repo ? `?repo=${encodeURIComponent(repo)}` : ''}`);
export const rebuildEnvironmentSnapshot = (id: string) =>
  call<{ snapshot_id: string; base_sha: string }>(`environments/${id}/snapshot`, 'POST', {});
/** New tasks then install in full. */
export const deleteEnvironmentSnapshot = (id: string) =>
  call<void>(`environments/${id}/snapshot`, 'DELETE');
export const getGlobalEnvironment = () => call<EnvironmentConfig>('environment-globals');
export const saveEnvironment = (
  value: Omit<EnvironmentConfig, 'variables'> & { variables: VariableEdit[] },
) => {
  const {
    id,
    name,
    repo,
    revision,
    setup_script,
    start_script,
    verify_script,
    update_script,
    actions,
    variables,
    team,
  } = value;
  return call<SavedEnvironment>(id ? `environments/${id}` : 'environments', id ? 'PATCH' : 'POST', {
    name,
    repo,
    revision,
    setup_script,
    start_script,
    verify_script,
    update_script: update_script ?? '',
    actions,
    variables: variableEditPayload(variables),
    // An environment's owner is chosen when it is created and never changes.
    ...(!id && team ? { team_id: team.id } : {}),
  });
};
export const saveGlobalVariables = (revision: number, variables: VariableEdit[]) =>
  call<SavedEnvironment>('environment-globals', 'PATCH', {
    revision,
    variables: variableEditPayload(variables),
  });
export const deleteEnvironment = (id: string, revision: number) =>
  call<void>(`environments/${id}?revision=${revision}`, 'DELETE');
export const setEnvironmentDefault = (
  repo: string,
  environment_id: string | null,
  revision: number,
) =>
  call<unknown>(`environment-default?repo=${encodeURIComponent(repo)}`, 'PUT', {
    environment_id,
    revision,
  });
export const copyEnvironment = (
  id: string,
  revision: number,
  repo: string,
  name: string,
  key: string,
  /** Omitted copies to yourself. */
  teamId?: string | null,
) =>
  call<SavedEnvironment>(
    `environments/${id}/copy`,
    'POST',
    { revision, repo, name, ...(teamId ? { team_id: teamId } : {}) },
    key,
  );
export const getEnvironmentHistory = (id: string, global = false) =>
  call<{ versions: SavedEnvironment[] }>(
    `${global ? 'environment-globals' : `environments/${id}`}/versions`,
  );
export const restoreEnvironment = (
  id: string,
  revision: number,
  source_revision: number,
  global = false,
) =>
  call<SavedEnvironment>(
    `${global ? 'environment-globals' : `environments/${id}`}/restore`,
    'POST',
    { revision, source_revision },
  );
export const previewEnvironmentImport = (
  environment_id: string | null,
  revision: number,
  text: string,
) =>
  call<{
    /** The versions it was made against, which importing it names. */
    revision: number;
    global_revision: number;
    variables: { name: string; operation: string; secret: boolean; secret_allowed: boolean }[];
  }>('environment-import/preview', 'POST', {
    environment_id,
    revision,
    text,
  });
export const importEnvironmentVariables = (
  environment_id: string | null,
  revision: number,
  global_revision: number,
  text: string,
  ordinary_names: string[] = [],
) =>
  call<SavedEnvironment>('environment-import', 'POST', {
    environment_id,
    revision,
    global_revision,
    text,
    ordinary_names,
  });
export const suggestEnvironmentScript = (repo: string) =>
  call<{ suggestions: { file: string; script: string }[] }>(
    'environment-script-suggestions',
    'POST',
    { repo },
  );
/**
 * A test whose response was lost may be running: the retry carries the same key, so the control
 * plane answers with that run instead of refusing a second one.
 */
const pendingTests = new Map<string, string>();

export async function testEnvironment(
  environment_id: string,
  environment_revision: number,
  global_revision: number,
): Promise<EnvironmentRun> {
  const scope = `${environment_id}:${environment_revision}:${global_revision}`;
  const key = pendingTests.get(scope) ?? crypto.randomUUID();
  pendingTests.set(scope, key);
  // Kept on any failure: the control plane records a key only with the run it made.
  const run = await call<EnvironmentRun>(
    'environment-runs',
    'POST',
    { environment_id, environment_revision, global_revision },
    key,
  );
  if (pendingTests.get(scope) === key) pendingTests.delete(scope);
  return run;
}
export const getEnvironmentRun = (id: string, signal?: AbortSignal) =>
  call<EnvironmentRun>(`environment-runs/${id}`, 'GET', undefined, undefined, signal);
export const cancelEnvironmentRun = (id: string) =>
  call<EnvironmentRun>(`environment-runs/${id}/cancel`, 'POST');
export const getWorkspaceEnvironment = (jobId: string, signal?: AbortSignal) =>
  call<EnvironmentBinding>(`jobs/${jobId}/thread/environment`, 'GET', undefined, undefined, signal);
export const retryWorkspaceEnvironment = (jobId: string) =>
  call<unknown>(`jobs/${jobId}/thread/environment/retry`, 'POST');
export const startEnvironmentAction = (jobId: string, actionId: string, key: string) =>
  call<ActionRun>(
    `jobs/${jobId}/thread/environment/actions/${actionId}/runs`,
    'POST',
    undefined,
    key,
  );
export const getEnvironmentActionRun = (id: string, signal?: AbortSignal) =>
  call<ActionRun>(`environment-action-runs/${id}`, 'GET', undefined, undefined, signal);
export const stopEnvironmentAction = (id: string) =>
  call<ActionRun>(`environment-action-runs/${id}/stop`, 'POST');

export const refreshWorkspaceRuntime = (jobId: string, runtime_revision: number) =>
  call<unknown>(`jobs/${jobId}/thread/environment/runtime`, 'POST', { runtime_revision });
export const skipWorkspaceStart = (jobId: string) =>
  call<unknown>(`jobs/${jobId}/thread/environment/skip-start`, 'POST');
