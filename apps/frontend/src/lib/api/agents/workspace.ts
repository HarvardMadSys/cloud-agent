import { fetchWithAuth } from '../client';
import type { ApiSchemas } from '../generated';
import { expectOk, jsonRequest, requestJson, withQuery } from '../request';
import type { Sent } from '../sent';

export type AgentJobFileStatus = NonNullable<ApiSchemas['AgentWorkspaceEntry']['status']>;

export type AgentJobFileEntryApi = Sent<ApiSchemas['AgentWorkspaceEntry']>;

/**
 * The server leaves `content_base64` and `media_type` out when they are null, and sends `profiling`
 * only on a measured read, which the client does not make.
 */
type AgentWorkspaceApi = Sent<
  Omit<ApiSchemas['AgentWorkspaceResponse'], 'content_base64' | 'media_type' | 'profiling'>
> &
  Pick<ApiSchemas['AgentWorkspaceResponse'], 'content_base64' | 'media_type'>;

/** Split by `kind`, so that a view of one kind takes only that kind. */
export type AgentJobDirectoryApi = AgentWorkspaceApi & { kind: 'directory' };
export type AgentJobFileApi = AgentWorkspaceApi & { kind: 'file' };
export type AgentJobSymlinkApi = AgentWorkspaceApi & { kind: 'symlink' };

export type AgentJobFilesApi = AgentJobDirectoryApi | AgentJobFileApi | AgentJobSymlinkApi;

/** `editing` opens a file up to the size that a save accepts, not only a preview's. */
export async function getAgentJobFiles(
  jobId: string,
  path = '',
  editing = false,
): Promise<AgentJobFilesApi> {
  return requestJson(
    withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/files`, {
      path,
      editing: editing || undefined,
    }),
  );
}

/** Replaces one UTF-8 text file, or makes it in a folder that exists. */
export async function writeAgentJobFile(
  jobId: string,
  path: string,
  content: string,
): Promise<AgentJobFilesApi> {
  return requestJson(
    withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/files`, { path }),
    jsonRequest('PUT', { content }),
  );
}

export type AgentWorkspaceImageApi = Sent<ApiSchemas['AgentWorkspaceImage']>;

export type AgentWorkspaceImagesApi = Sent<ApiSchemas['AgentWorkspaceImagesResponse']>;

export async function listAgentJobArtifactImages(jobId: string): Promise<AgentWorkspaceImagesApi> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/artifacts/images?since=0`);
}

/** PNG, JPEG, GIF or WebP; its bound is larger than a file preview's. */
export async function getAgentJobImage(
  jobId: string,
  path: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const resp = await fetchWithAuth(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/files/image?path=${encodeURIComponent(path)}`,
    { signal },
  );
  await expectOk(resp);
  return resp.blob();
}

/** The most a file download answers. */
export const FILE_DOWNLOAD_MAX_BYTES = 10 * 1024 * 1024;

/** One file of any kind, past what a preview holds. */
export async function downloadAgentJobFile(
  jobId: string,
  path: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const resp = await fetchWithAuth(
    withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/files/download`, { path }),
    { signal },
  );
  await expectOk(resp);
  return resp.blob();
}

/** One file as it was before the changes the Git view shows, with the same limit. */
export async function downloadAgentJobBaseFile(
  jobId: string,
  path: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const resp = await fetchWithAuth(
    withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/git/file`, { path }),
    { signal },
  );
  await expectOk(resp);
  return resp.blob();
}

export type AgentGitChangeApi = Sent<Omit<ApiSchemas['AgentGitChange'], 'repo' | 'mount_path'>> &
  Pick<ApiSchemas['AgentGitChange'], 'repo' | 'mount_path'>;

export type AgentGitCommitApi = Sent<Omit<ApiSchemas['AgentGitCommit'], 'repo' | 'mount_path'>> &
  Pick<ApiSchemas['AgentGitCommit'], 'repo' | 'mount_path'>;

export type AgentGitLeftOutApi = Sent<Omit<ApiSchemas['AgentGitLeftOut'], 'repo' | 'mount_path'>> &
  Pick<ApiSchemas['AgentGitLeftOut'], 'repo' | 'mount_path'>;

export type AgentGitRepositoryMetadataApi = Sent<
  Omit<ApiSchemas['AgentGitRepositoryMetadata'], 'changes'>
> & {
  changes: AgentGitChangeApi[];
};

export type AgentGitRepositoryWorkspaceApi = Sent<
  Omit<ApiSchemas['AgentGitRepositoryWorkspace'], 'changes' | 'commits' | 'left_out'>
> & {
  changes: AgentGitChangeApi[];
  commits: AgentGitCommitApi[];
  left_out: AgentGitLeftOutApi[];
};

export type AgentGitWorkspaceMetadataApi = Sent<
  Omit<ApiSchemas['AgentGitWorkspaceMetadataResponse'], 'changes' | 'repositories'>
> & {
  changes: AgentGitChangeApi[];
  repositories?: AgentGitRepositoryMetadataApi[] | null;
};

export type AgentGitWorkspaceApi = Sent<
  Omit<ApiSchemas['AgentGitWorkspaceResponse'], 'changes' | 'commits' | 'left_out' | 'repositories'>
> & {
  changes: AgentGitChangeApi[];
  commits: AgentGitCommitApi[];
  left_out: AgentGitLeftOutApi[];
  repositories?: AgentGitRepositoryWorkspaceApi[] | null;
};

/** The most changed files a status read lists. A longer list is read when it is shown. */
const LISTED_CHANGES = 200;

/** How many files changed, and which while they are few. */
export async function getAgentJobGitMetadata(jobId: string): Promise<AgentGitWorkspaceMetadataApi> {
  return requestJson(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/git/metadata?changes_limit=${LISTED_CHANGES}`,
  );
}

/** Every changed file, however many. */
export async function listAgentJobGitChanges(jobId: string): Promise<AgentGitWorkspaceMetadataApi> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/git/metadata`);
}

export async function getAgentJobGit(jobId: string): Promise<AgentGitWorkspaceApi> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/git`);
}

/** The UTF-8 name when the server sent one, else the ASCII fallback. */
export function attachmentFilename(header: string | null): string | null {
  if (!header) return null;
  const encoded = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim());
    } catch {
      // A malformed escape falls back to the plain name below.
    }
  }
  const plain = /filename\s*=\s*"([^"]+)"/i.exec(header);
  return plain ? plain[1] : null;
}

export async function readDownload(resp: Response, fallbackName: string) {
  await expectOk(resp);
  const filename = attachmentFilename(resp.headers.get('Content-Disposition')) ?? fallbackName;
  return { blob: await resp.blob(), filename };
}

/**
 * One gzipped tar. Fetched rather than opened as a link, so that a refusal is reported on the page
 * instead of replacing it.
 */
export async function downloadAgentWorkspace(
  jobId: string,
): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetchWithAuth(`/v1/agent/jobs/${encodeURIComponent(jobId)}/workspace/archive`);
  return readDownload(resp, 'workspace.tar.gz');
}
