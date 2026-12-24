import { fetchWithAuth } from '../client';
import { expectOk, requestJson, withQuery } from '../request';

export type AgentJobFileStatus = 'added' | 'modified' | 'deleted';

export interface AgentJobFileEntryApi {
  name: string;
  path: string;
  kind: 'file' | 'directory' | 'symlink';
  status?: AgentJobFileStatus | null;
  size?: number | null;
  binary?: boolean;
  truncated?: boolean;
  omitted_reason?: string | null;
}

export interface AgentJobDirectoryApi {
  path: string;
  kind: 'directory';
  entries: AgentJobFileEntryApi[] | null;
  /** Over the host's entry limit, or holds a name that is not UTF-8. */
  truncated?: boolean;
  writable?: boolean;
  source?: 'workspace';
}

export interface AgentJobFileApi {
  path: string;
  kind: 'file';
  content: string | null;
  content_base64?: string | null;
  media_type?: 'image/png' | 'image/jpeg' | 'image/gif' | 'image/webp' | null;
  size: number | null;
  binary: boolean;
  truncated: boolean;
  status?: AgentJobFileStatus | null;
  omitted_reason?: string | null;
  writable?: boolean;
  source?: 'workspace';
}

export interface AgentJobSymlinkApi {
  path: string;
  kind: 'symlink';
  status?: AgentJobFileStatus | null;
  omitted_reason?: string | null;
  writable?: boolean;
  source?: 'workspace';
}

export type AgentJobFilesApi = AgentJobDirectoryApi | AgentJobFileApi | AgentJobSymlinkApi;

export async function getAgentJobFiles(jobId: string, path = ''): Promise<AgentJobFilesApi> {
  return requestJson(withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/files`, { path }));
}

export interface AgentWorkspaceImageApi {
  path: string;
  size: number;
  /** Unix time in seconds. */
  modified_at: number;
}

export interface AgentWorkspaceImagesApi {
  images: AgentWorkspaceImageApi[];
  /** More images, or more entries to look through, were left out. */
  truncated: boolean;
}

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

export interface AgentGitWorkspaceMetadataApi {
  available: boolean;
  /** Opaque fingerprint of the base-relative workspace view. */
  revision?: string | null;
  branch: string;
  changes: Array<{ code: string; path: string }>;
  change_count?: number;
  /** More files changed than the read asked to list: `change_count` counts them. */
  changes_omitted?: boolean;
  /** The full view is known to be larger than the host returns. */
  too_large?: boolean;
}

/** A path whose changes the patch cannot hold. A folder's ends with a slash. */
export interface AgentGitLeftOutApi {
  path: string;
  /** Only its own user may read it, or it is a repository of its own without a commit. */
  reason: 'unreadable' | 'no_commit';
}

export interface AgentGitWorkspaceApi extends AgentGitWorkspaceMetadataApi {
  patch: string;
  left_out?: AgentGitLeftOutApi[];
  commits: Array<{
    sha: string;
    short_sha: string;
    subject: string;
    author: string;
    authored_at: string;
  }>;
}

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
