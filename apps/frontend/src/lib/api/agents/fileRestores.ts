import type { ApiSchemas } from '../generated';
import { jsonRequest, requestJson, withQuery } from '../request';
import type { Sent } from '../sent';
import { worded } from '@/lib/utils/errors';

export type FileChangesApi = Sent<ApiSchemas['FileChanges']>;

export type FileRestoreApi = Sent<ApiSchemas['FileRestore']>;

export type FilesNotSavedApi = NonNullable<ApiSchemas['AgentJobResponse']['files_not_saved']>;

const path = (jobId: string) => `/v1/agent/jobs/${encodeURIComponent(jobId)}/files/restore`;

const REFUSALS = {
  files_no_longer_saved: 'restore.noLongerSaved',
  restore_outdated: 'restore.outdated',
  restore_unanswered: 'restore.noAnswer',
} as const;

/** What a restore to before the turn would change now, or with `reverses` the undoing of one. */
export async function previewFileRestore(
  jobId: string,
  reverses?: string | null,
): Promise<FileChangesApi> {
  return requestJson<FileChangesApi>(withQuery(path(jobId), { reverses })).catch(worded(REFUSALS));
}

/** Sent again under the same `requestId`, it is not done again. */
export async function restoreFiles(
  jobId: string,
  requestId: string,
  reverses?: string | null,
): Promise<FileRestoreApi> {
  return requestJson<FileRestoreApi>(
    path(jobId),
    jsonRequest('POST', { request_id: requestId, reverses }),
  ).catch(worded(REFUSALS));
}

/** The restores of the files the conversation shares with its forks, newest first. */
export async function listFileRestores(jobId: string): Promise<FileRestoreApi[]> {
  const answer = await requestJson<Sent<ApiSchemas['FileRestoreList']>>(`${path(jobId)}s`);
  return answer.restores;
}
