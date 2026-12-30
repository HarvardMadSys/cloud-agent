import { fetchWithAuth, jsonOrThrow } from './client';
import type { ApiSchemas } from './generated';
import type { Sent } from './sent';

export type EnvironmentPhase = ApiSchemas['SavedVariableView']['phase'];
/** A saved variable, one a workspace was prepared with, or one typed and not yet saved. */
export type EnvironmentVariable = Pick<
  ApiSchemas['SavedVariableView'],
  'name' | 'secret' | 'phase' | 'value'
> &
  /** `is_set` is false for an empty value, which is all that tells of a Secret's. */
  Partial<Pick<ApiSchemas['SavedVariableView'], 'is_set'>> &
  Partial<Pick<ApiSchemas['RuntimeVariableView'], 'source'>>;
export interface VariableEdit extends Omit<EnvironmentVariable, 'value' | 'is_set'> {
  operation: 'keep' | 'replace' | 'remove';
  value?: string | null;
  original_name?: string;
  /** The saved type, so that returning to it with nothing typed keeps the saved value. */
  original_secret?: boolean;
  /** A Secret's is never known here. */
  original_value?: string;
  /** A Secret that was saved without a value. */
  original_empty?: boolean;
}
/**
 * Leaves out what a save would be refused for: removing a row that was never saved, and removing a
 * saved name that was added again.
 */
export function variableEditPayload(variables: VariableEdit[]) {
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
/** The server sends `cwd` with every saved action. */
export type EnvironmentAction = Sent<ApiSchemas['EnvironmentAction']>;
/**
 * A step a host reported. The schema leaves it free-form, as hosts choose its keys; these are the
 * ones they send.
 */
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
export type EnvironmentSnapshotSummary = ApiSchemas['EnvironmentSnapshotSummary'];
export type EnvironmentRun = Omit<ApiSchemas['EnvironmentRunView'], 'steps'> & {
  steps: EnvironmentStep[];
};
export type EnvironmentTeam = ApiSchemas['EnvironmentTeamView'];
type WithActions<T> = Omit<T, 'actions'> & { actions: EnvironmentAction[] };
export type SavedEnvironment = WithActions<ApiSchemas['EnvironmentView']>;
export type ListedEnvironment = WithActions<ApiSchemas['EnvironmentListEntry']>;
export type EnvironmentVersion = WithActions<ApiSchemas['EnvironmentVersion']>;
export type GlobalEnvironment = WithActions<ApiSchemas['GlobalEnvironmentView']>;
/**
 * What the dialog edits: a saved environment, a listed one, a version in its history, the owner's
 * global variables, or a new one (`id` null until first saved).
 */
export type EnvironmentConfig = Omit<
  SavedEnvironment,
  'id' | 'repo' | 'variables' | 'team' | 'can_edit' | 'archived' | 'updated_at'
> &
  Partial<Pick<SavedEnvironment, 'team' | 'can_edit' | 'archived' | 'updated_at'>> &
  Partial<Pick<ListedEnvironment, 'is_default' | 'default_revision' | 'latest_test' | 'snapshot'>> &
  Partial<Pick<EnvironmentVersion, 'created_at' | 'changes'>> & {
    id: string | null;
    repo: string | null;
    variables: EnvironmentVariable[];
  };
export type EnvironmentBinding = Omit<
  ApiSchemas['WorkspaceEnvironmentView'],
  'actions' | 'steps'
> & {
  actions: EnvironmentAction[];
  steps: EnvironmentStep[];
};
export type ActionRunView = ApiSchemas['EnvironmentActionRunView'];
/** What a workspace's list of latest runs shares with a run read on its own. */
export type ActionRun = Pick<ActionRunView, keyof ApiSchemas['WorkspaceActionRun']>;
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
  call<
    Omit<ApiSchemas['EnvironmentList'], 'environments' | 'globals'> & {
      environments: ListedEnvironment[];
      globals: GlobalEnvironment;
    }
  >(`environments${repo ? `?repo=${encodeURIComponent(repo)}` : ''}`);
export const rebuildEnvironmentSnapshot = (id: string) =>
  call<ApiSchemas['SnapshotQueued']>(`environments/${id}/snapshot`, 'POST', {});
/** New tasks then install in full. */
export const deleteEnvironmentSnapshot = (id: string) =>
  call<void>(`environments/${id}/snapshot`, 'DELETE');
export const getGlobalEnvironment = () => call<GlobalEnvironment>('environment-globals');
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
  call<ApiSchemas['EnvironmentDefault']>(
    `environment-default?repo=${encodeURIComponent(repo)}`,
    'PUT',
    {
      environment_id,
      revision,
    },
  );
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
/** The newest 50 versions, or the newest 50 of those before the revision `before`. */
export const getEnvironmentHistory = (id: string, global = false, before?: number) =>
  call<{ versions: EnvironmentVersion[] }>(
    `${global ? 'environment-globals' : `environments/${id}`}/versions${before ? `?before=${before}` : ''}`,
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
/** Its `revision` and `global_revision`, the versions it was made against, go with the import. */
export const previewEnvironmentImport = (
  environment_id: string | null,
  revision: number,
  text: string,
) =>
  call<ApiSchemas['EnvironmentImportPreview']>('environment-import/preview', 'POST', {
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
  call<ApiSchemas['ScriptSuggestions']>('environment-script-suggestions', 'POST', { repo });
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
/** The scripts run before the answer, and an edge proxy gives up a silent request long before. */
export async function retryWorkspaceEnvironment(jobId: string): Promise<unknown> {
  const ask = await import('./progressAnswer').then(
    ({ fetchWithProgress }) =>
      (path: string, init: RequestInit) =>
        fetchWithProgress(path, init, () => undefined),
    () => fetchWithAuth,
  );
  const path = `/v1/agent/jobs/${jobId}/thread/environment/retry`;
  return jsonOrThrow(await ask(path, { method: 'POST', cache: 'no-store' }));
}
export const startEnvironmentAction = (jobId: string, actionId: string, key: string) =>
  call<ActionRunView>(
    `jobs/${jobId}/thread/environment/actions/${actionId}/runs`,
    'POST',
    undefined,
    key,
  );
export const getEnvironmentActionRun = (id: string, signal?: AbortSignal) =>
  call<ActionRunView>(`environment-action-runs/${id}`, 'GET', undefined, undefined, signal);
export const stopEnvironmentAction = (id: string) =>
  call<ActionRunView>(`environment-action-runs/${id}/stop`, 'POST');

export const refreshWorkspaceRuntime = (jobId: string, runtime_revision: number) =>
  call<ApiSchemas['RuntimeRefreshed']>(`jobs/${jobId}/thread/environment/runtime`, 'POST', {
    runtime_revision,
  });
export const skipWorkspaceStart = (jobId: string) =>
  call<ApiSchemas['StartSkipped']>(`jobs/${jobId}/thread/environment/skip-start`, 'POST');
