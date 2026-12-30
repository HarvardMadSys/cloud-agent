import { describe, expect, it } from 'vitest';

import {
  lineChurn,
  operationChurn,
  operationKey,
  rowHasUnsettled,
  splitPath,
} from '@/components/features/agents/context/fileActivityPresent';
import { fileOperation, fileRow } from '@/test/contextCalls';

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
    expect(lineChurn(fileRow({ added: 10, removed: 4 }))).toEqual({
      added: '+10',
      removed: '−4',
      unknown: false,
    });
  });

  it('shows a dash for an unknown side instead of zero', () => {
    expect(lineChurn(fileRow({ added: 10, removed_unknown_ops: 2 }))).toEqual({
      added: '+10',
      removed: '—',
      unknown: true,
    });
  });

  it('reports both sides unknown', () => {
    expect(lineChurn(fileRow({ added_unknown_ops: 1, removed_unknown_ops: 1 }))).toEqual({
      added: '—',
      removed: '—',
      unknown: true,
    });
  });

  it('shows a real zero as zero, because the record proved it', () => {
    expect(lineChurn(fileRow({ added: 0, removed: 0 }))).toEqual({
      added: '+0',
      removed: '−0',
      unknown: false,
    });
  });
});

describe('operationChurn', () => {
  it('is absent for a read or a search', () => {
    expect(operationChurn(fileOperation({ kind: 'read' }))).toBeNull();
    expect(operationChurn(fileOperation({ kind: 'search' }))).toBeNull();
  });

  it('keeps an unknown side a dash', () => {
    expect(operationChurn(fileOperation({ removed: null }))).toEqual({
      added: '+4',
      removed: '—',
      unknown: true,
    });
  });

  it('reports both unknown for a write with no computable delta', () => {
    expect(operationChurn(fileOperation({ added: null, removed: null }))).toEqual({
      added: '—',
      removed: '—',
      unknown: true,
    });
  });
});

describe('unsettled', () => {
  it('flags failed and unanswered operations', () => {
    expect(rowHasUnsettled(fileRow())).toBe(false);
    expect(rowHasUnsettled(fileRow({ failed: 1 }))).toBe(true);
    expect(rowHasUnsettled(fileRow({ not_recorded: 2 }))).toBe(true);
  });
});

describe('operationKey', () => {
  it('keeps two sections of one patch that work on the same file apart', () => {
    const keys = [1, 3, null].map((patch_index) => operationKey(fileOperation({ patch_index })));
    expect(new Set(keys).size).toBe(3);
  });
});
