import { describe, expect, it } from 'vitest';

import type { FileActivityRowApi, FileOperationApi } from '@/lib/api/agents/fileActivity';
import {
  lineChurn,
  operationChurn,
  operationKey,
  rowHasUnsettled,
  splitPath,
} from '@/components/features/agents/context/fileActivityPresent';

function row(overrides: Partial<FileActivityRowApi> = {}): FileActivityRowApi {
  return {
    path: '/workspace/src/app.ts',
    name: 'app.ts',
    type_label: 'TS',
    file_kind: 'code',
    reads: 2,
    writes: 1,
    searches: 0,
    images: 0,
    failed: 0,
    pending: 0,
    not_recorded: 0,
    added: 10,
    removed: 4,
    added_unknown_ops: 0,
    removed_unknown_ops: 0,
    operations: 3,
    last_at: '2026-10-31T09:00:00Z',
    ...overrides,
  };
}

function operation(overrides: Partial<FileOperationApi> = {}): FileOperationApi {
  return {
    call_id: 'call-1',
    event_id: 4,
    result_event_id: 5,
    attempt_id: 2,
    attempt_no: 1,
    job_id: 'job-1',
    turn_no: 3,
    at: '2026-10-31T08:00:00Z',
    tool: 'Edit',
    action: 'edit',
    kind: 'edit',
    status: 'succeeded',
    path: '/workspace/src/app.ts',
    path_basis: 'cwd_relative',
    added: 2,
    removed: 1,
    patch_index: null,
    patch_files: null,
    renamed_to: null,
    subagent: false,
    superseded: false,
    clipped: false,
    ...overrides,
  };
}

describe('splitPath', () => {
  it('keeps the directory and its trailing slash with the directory', () => {
    expect(splitPath('/workspace/src/app.ts')).toEqual({
      directory: '/workspace/src/',
      name: 'app.ts',
    });
  });

  it('handles a path with no directory', () => {
    expect(splitPath('app.ts')).toEqual({ directory: '', name: 'app.ts' });
  });

  it('keeps a Unicode name whole', () => {
    expect(splitPath('/w/深い/ファイル.py')).toEqual({
      directory: '/w/深い/',
      name: 'ファイル.py',
    });
  });

  it('keeps a long path intact rather than cutting it', () => {
    const long = `/w/${'segment/'.repeat(80)}file.ts`;
    expect(splitPath(long).name).toBe('file.ts');
    expect(splitPath(long).directory.endsWith('segment/')).toBe(true);
  });
});

describe('lineChurn', () => {
  it('shows both sides when both were recorded', () => {
    expect(lineChurn(row())).toEqual({ added: '+10', removed: '−4', unknown: false });
  });

  it('shows a dash for an unknown side instead of zero', () => {
    expect(lineChurn(row({ removed_unknown_ops: 2 }))).toEqual({
      added: '+10',
      removed: '—',
      unknown: true,
    });
  });

  it('reports both sides unknown', () => {
    expect(lineChurn(row({ added_unknown_ops: 1, removed_unknown_ops: 1 }))).toEqual({
      added: '—',
      removed: '—',
      unknown: true,
    });
  });

  it('shows a real zero as zero, because the record proved it', () => {
    expect(lineChurn(row({ added: 0, removed: 0 }))).toEqual({
      added: '+0',
      removed: '−0',
      unknown: false,
    });
  });
});

describe('operationChurn', () => {
  it('is absent for a read or a search', () => {
    expect(operationChurn(operation({ kind: 'read' }))).toBeNull();
    expect(operationChurn(operation({ kind: 'search' }))).toBeNull();
  });

  it('keeps an unknown side a dash', () => {
    expect(operationChurn(operation({ removed: null }))).toEqual({
      added: '+2',
      removed: '—',
      unknown: true,
    });
  });

  it('reports both unknown for a write with no computable delta', () => {
    expect(operationChurn(operation({ added: null, removed: null }))).toEqual({
      added: '—',
      removed: '—',
      unknown: true,
    });
  });
});

describe('unsettled', () => {
  it('flags failed and unanswered operations', () => {
    expect(rowHasUnsettled(row())).toBe(false);
    expect(rowHasUnsettled(row({ failed: 1 }))).toBe(true);
    expect(rowHasUnsettled(row({ not_recorded: 2 }))).toBe(true);
  });
});

describe('operationKey', () => {
  it('identifies a call and its patch section', () => {
    expect(operationKey(operation())).toBe('2:call-1');
    expect(operationKey(operation({ patch_index: 2 }))).toBe('2:call-1:2');
  });

  it('falls back to the event id when no call id was recorded', () => {
    expect(operationKey(operation({ call_id: null, event_id: 9 }))).toBe('2:event-9');
  });

  it('keeps the same two calls on one file apart', () => {
    const first = operation({ call_id: 'a' });
    const second = operation({ call_id: 'b' });
    expect(operationKey(first)).not.toBe(operationKey(second));
  });
});
