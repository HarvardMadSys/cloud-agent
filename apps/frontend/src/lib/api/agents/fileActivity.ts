import { getJsonOrNull, withQuery } from '../request';

// Added and removed lines are cumulative recorded churn, never the workspace's Git diff; a count
// the record did not carry is null.

export type FileActivitySort = 'active' | 'lines' | 'latest' | 'path' | 'name';
export type FileActivityFilter = 'all' | 'read' | 'written' | 'searched' | 'images';
export type FileOperationKind = 'read' | 'write' | 'edit' | 'search' | 'image';
export type FileOperationStatus =
  | 'succeeded'
  | 'failed'
  | 'skipped'
  | 'cancelled'
  | 'pending'
  | 'not_recorded';
export type FilePathBasis = 'absolute' | 'cwd_relative' | 'relative' | 'unknown';
export type FileKind = 'code' | 'data' | 'markup' | 'image' | 'shell' | 'text' | 'other';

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

export interface FileActivityRowApi {
  path: string;
  name: string;
  type_label: string;
  file_kind: FileKind;
  reads: number;
  writes: number;
  searches: number;
  images: number;
  failed: number;
  pending: number;
  not_recorded: number;
  added: number;
  removed: number;
  /** Write and edit operations whose line count was not recorded. */
  added_unknown_ops: number;
  removed_unknown_ops: number;
  last_at: string | null;
}

export interface FileActivityTotalsApi {
  files: number;
  added: number;
  removed: number;
  added_unknown_files: number;
  removed_unknown_files: number;
  /** File-shaped calls with no usable path. */
  unknown_path_operations: number;
  /** Searches whose scope named no file. */
  search_unknown_scope: number;
}

export interface FileActivityCoverageApi {
  turns: number;
  attempts: number;
  events_scanned: number;
  /** The scan stopped at its bound: older operations are not in this view. */
  events_capped: boolean;
}

export interface FileActivityApi {
  generated_at: string;
  totals: FileActivityTotalsApi;
  filter_counts: Partial<Record<FileActivityFilter, number>>;
  coverage: FileActivityCoverageApi;
  files: FileActivityRowApi[];
  next_cursor: string | null;
}

export interface FileOperationApi {
  call_id: string | null;
  event_id: number;
  result_event_id: number | null;
  attempt_id: number;
  attempt_no: number;
  job_id: string;
  turn_no: number;
  at: string | null;
  tool: string;
  action: string;
  kind: FileOperationKind;
  status: FileOperationStatus;
  path: string | null;
  path_basis: FilePathBasis;
  added: number | null;
  removed: number | null;
  patch_index: number | null;
  patch_files: number | null;
  renamed_to: string | null;
  subagent: boolean;
  superseded: boolean;
  clipped: boolean;
}

export interface FileOperationsPageApi {
  total: number;
  operations: FileOperationApi[];
  has_earlier: boolean;
  next_cursor: string | null;
}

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
