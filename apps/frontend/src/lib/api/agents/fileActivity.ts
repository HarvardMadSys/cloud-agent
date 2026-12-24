import type { ApiSchemas } from '../generated';
import { getJsonOrNull, withQuery } from '../request';
import type { Sent } from '../sent';

// Added and removed lines are cumulative recorded churn, never the workspace's Git diff; a count
// the record did not carry is null.

export type FileActivitySort = 'active' | 'lines' | 'latest' | 'path' | 'name';
export type FileActivityFilter = 'all' | 'read' | 'written' | 'searched' | 'images';
export type FileOperationKind = ApiSchemas['FileOperation']['kind'];
export type FileOperationStatus = ApiSchemas['FileOperation']['status'];
export type FilePathBasis = NonNullable<ApiSchemas['FileOperation']['path_basis']>;
export type FileKind = ApiSchemas['FileActivityRow']['file_kind'];

export const FILE_ACTIVITY_SORTS: readonly FileActivitySort[] = [
  'active',
  'lines',
  'latest',
  'path',
  'name',
];

export const FILE_ACTIVITY_FILTERS: readonly FileActivityFilter[] = [
  'all',
  'read',
  'written',
  'searched',
  'images',
];

export type FileActivityRowApi = Sent<ApiSchemas['FileActivityRow']>;

export type FileActivityTotalsApi = Sent<ApiSchemas['FileActivityTotals']>;

/** `events_capped`: the scan stopped at its bound, so older operations are not in this view. */
export type FileActivityCoverageApi = Sent<ApiSchemas['FileActivityCoverage']>;

export type FileActivityApi = Sent<ApiSchemas['FileActivityView']>;

export type FileOperationApi = Sent<ApiSchemas['FileOperation']>;

export type FileOperationsPageApi = Sent<ApiSchemas['FileOperationsPage']>;

export interface FileActivityQuery {
  sort?: FileActivitySort;
  filter?: FileActivityFilter;
  q?: string;
  cursor?: string | null;
  limit?: number;
}

/** Null when the conversation is not the caller's. */
export async function getAgentFileActivity(
  jobId: string,
  query: FileActivityQuery = {},
  signal?: AbortSignal,
): Promise<FileActivityApi | null> {
  const path = `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/files`;
  return getJsonOrNull(
    withQuery(path, {
      sort: query.sort ?? 'active',
      filter: query.filter ?? 'all',
      q: query.q,
      cursor: query.cursor,
      limit: query.limit,
    }),
    signal,
  );
}

export async function getAgentFileOperations(
  jobId: string,
  path: string,
  query: { cursor?: string | null; limit?: number } = {},
  signal?: AbortSignal,
): Promise<FileOperationsPageApi | null> {
  const operations = `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/files/operations`;
  return getJsonOrNull(withQuery(operations, { path, ...query }), signal);
}
