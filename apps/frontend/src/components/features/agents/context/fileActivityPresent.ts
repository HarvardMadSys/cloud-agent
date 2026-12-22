import type {
  FileActivityFilter,
  FileActivityRowApi,
  FileActivitySort,
  FileOperationApi,
  FileOperationKind,
  FileOperationStatus,
  FilePathBasis,
} from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { CHIP } from '@/components/features/agents/chipInks';

export const SORT_LABEL: Record<FileActivitySort, TranslationKey> = {
  active: 'files.sort.active',
  lines: 'files.sort.lines',
  latest: 'files.sort.latest',
  path: 'files.sort.path',
  name: 'files.sort.name',
};

export const FILTER_LABEL: Record<FileActivityFilter, TranslationKey> = {
  all: 'files.filter.all',
  read: 'files.filter.read',
  written: 'files.filter.written',
  searched: 'files.filter.searched',
  images: 'files.filter.images',
};

export const KIND_LABEL: Record<FileOperationKind, TranslationKey> = {
  read: 'files.op.read',
  write: 'files.op.write',
  edit: 'files.op.edit',
  search: 'files.op.search',
  image: 'files.op.image',
};

export const STATUS_LABEL: Record<FileOperationStatus, TranslationKey> = {
  succeeded: 'files.status.succeeded',
  failed: 'files.status.failed',
  skipped: 'files.status.skipped',
  cancelled: 'files.status.cancelled',
  pending: 'files.status.pending',
  not_recorded: 'files.status.not_recorded',
};

/**
 * A failed, running or unanswered call is a warning; one skipped or stopped on purpose did not
 * fail, so it keeps the row's grey.
 */
export const STATUS_TONE: Record<FileOperationStatus, string> = {
  succeeded: '',
  failed: 'text-status-warning',
  skipped: '',
  cancelled: '',
  pending: 'text-status-warning',
  not_recorded: 'text-status-warning',
};

export const BASIS_LABEL: Record<FilePathBasis, TranslationKey> = {
  absolute: 'files.basis.absolute',
  cwd_relative: 'files.basis.cwdRelative',
  relative: 'files.basis.relative',
  unknown: 'files.basis.unknown',
};

/** A path's directory (with its slash) and its name. */
export function splitPath(path: string): { directory: string; name: string } {
  const cut = path.lastIndexOf('/') + 1;
  return { directory: path.slice(0, cut), name: path.slice(cut) };
}

/** Whether a file has failed, pending or unanswered operations to disclose. */
export function rowHasUnsettled(row: FileActivityRowApi): boolean {
  return row.failed + row.pending + row.not_recorded > 0;
}

interface LineChurn {
  added: string;
  removed: string;
  /** Some side has no recorded number: a dash, never a zero. */
  unknown: boolean;
}

function churn(added: number | null, removed: number | null): LineChurn {
  return {
    added: added === null ? '—' : `+${added.toLocaleString('en-US')}`,
    removed: removed === null ? '—' : `−${removed.toLocaleString('en-US')}`,
    unknown: added === null || removed === null,
  };
}

export function lineChurn(row: FileActivityRowApi): LineChurn {
  return churn(
    row.added_unknown_ops > 0 ? null : row.added,
    row.removed_unknown_ops > 0 ? null : row.removed,
  );
}

/** One operation's own churn; none for an operation that writes nothing. */
export function operationChurn({ kind, added, removed }: FileOperationApi): LineChurn | null {
  return kind === 'write' || kind === 'edit' ? churn(added, removed) : null;
}

export const KIND_MARK: Record<string, string> = {
  code: CHIP.sky,
  data: CHIP.amber,
  markup: CHIP.violet,
  image: CHIP.pink,
  shell: CHIP.emerald,
  text: CHIP.slate,
  other: CHIP.slate,
};

export function operationKey(operation: FileOperationApi): string {
  const section = operation.patch_index === null ? '' : `:${operation.patch_index}`;
  const call = operation.call_id ?? `event-${operation.event_id}`;
  return `${operation.attempt_id}:${call}${section}`;
}
