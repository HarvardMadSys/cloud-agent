// The Commands and Files sections as the server sends them. A test names what it is about.

import type {
  CommandExecutionApi,
  FileActivityApi,
  FileActivityRowApi,
  FileOperationApi,
  FileOperationsPageApi,
  ThreadCommandsApi,
} from '@/lib/api/agents';

/** A command that completed. */
export function command(fields: Partial<CommandExecutionApi> = {}): CommandExecutionApi {
  return {
    span_id: '1:1',
    job_id: 'j1',
    turn_no: 1,
    attempt_no: 1,
    command: 'pytest -q',
    command_truncated: false,
    cwd: '/work',
    program: 'pytest',
    status: 'completed',
    exit_code: 0,
    background: false,
    superseded: false,
    at: '2026-10-30T09:00:00Z',
    duration_ms: 1_200,
    duration_measured: true,
    output_preview: 'ok',
    output_chars: 2,
    output_truncated: false,
    ...fields,
  };
}

/** The last page of `executions`, whose totals are those of the commands that settled. */
export function commandsPage(
  executions: CommandExecutionApi[],
  fields: Partial<ThreadCommandsApi> = {},
): ThreadCommandsApi {
  const total = executions.length;
  const failed = executions.filter(({ status }) => status === 'failed').length;
  const settled = failed + executions.filter(({ status }) => status === 'completed').length;
  const durations = executions.flatMap(({ duration_ms }) => duration_ms ?? []);
  const background = executions.filter((execution) => execution.background).length;
  return {
    generated_at: '2026-10-30T09:00:00Z',
    slow_cutoff_ms: 10_000,
    summary: {
      total,
      settled,
      failed,
      failure_rate: settled ? failed / settled : null,
      cumulative_ms: durations.reduce((sum, ms) => sum + ms, 0),
      durations_known: durations.length,
      durations_missing: total - durations.length,
      background,
    },
    coverage: {
      executions_total: total,
      executions_covered: total,
      truncated: false,
      copied_jobs_excluded: 0,
    },
    counts: { all: total, failed, slow: 0, background },
    attention: { slowest: null, failing: null, repeats: null, background },
    programs: [],
    executions,
    page: { total, next_cursor: null },
    program: null,
    ...fields,
  };
}

/** A file that was written once. */
export function fileRow(fields: Partial<FileActivityRowApi> = {}): FileActivityRowApi {
  const { path = '/workspace/src/app.ts' } = fields;
  return {
    path,
    name: path.split('/').at(-1)!,
    type_label: 'TS',
    file_kind: 'code',
    reads: 0,
    writes: 1,
    searches: 0,
    images: 0,
    failed: 0,
    pending: 0,
    not_recorded: 0,
    added: 0,
    removed: 0,
    added_unknown_ops: 0,
    removed_unknown_ops: 0,
    operations: 1,
    last_at: '2026-10-31T09:00:00Z',
    ...fields,
  };
}

/** The last page of `files`. */
export function filesPage(
  files: FileActivityRowApi[],
  {
    totals,
    ...fields
  }: Partial<Omit<FileActivityApi, 'totals'>> & {
    totals?: Partial<FileActivityApi['totals']>;
  } = {},
): FileActivityApi {
  return {
    generated_at: '2026-10-31T10:00:00Z',
    totals: {
      files: files.length,
      added: 0,
      removed: 0,
      added_unknown_files: 0,
      removed_unknown_files: 0,
      unattributed: 0,
      incomplete_changes: 0,
      ...totals,
    },
    filter_counts: { all: files.length, read: 0, written: files.length, searched: 0, images: 0 },
    coverage: { turns: 2, attempts: 2, calls: 40, capped: false },
    files,
    next_cursor: null,
    ...fields,
  };
}

/** A write that succeeded. */
export function fileOperation(fields: Partial<FileOperationApi> = {}): FileOperationApi {
  return {
    span_id: '2:1',
    job_id: 'j2',
    turn_no: 2,
    attempt_no: 1,
    at: '2026-10-31T09:00:00Z',
    tool: 'Write',
    action: 'write',
    kind: 'write',
    status: 'succeeded',
    path: '/workspace/src/app.ts',
    added: 4,
    removed: 1,
    patch_index: null,
    patch_files: null,
    renamed_to: null,
    subagent: false,
    superseded: false,
    clipped: false,
    ...fields,
  };
}

/** The last page of `operations`. */
export function operationsPage(
  operations: FileOperationApi[],
  fields: Partial<FileOperationsPageApi> = {},
): FileOperationsPageApi {
  return { total: operations.length, operations, next_cursor: null, ...fields };
}
