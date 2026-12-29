// @vitest-environment node
import { describe, expect, it } from 'vitest';

import {
  EMPTY_SELECTION,
  MEASUREMENTS_PATH,
  linkedFilters,
  namesRecords,
  parseAttemptId,
  selectionFromQuery,
  selectionHref,
  selectionQuery,
} from './selection';

describe('selection and links', () => {
  it('reads a full selection out of a URL, repeats included', () => {
    const { selection, error } = selectionFromQuery(
      'run=run-1&measurement=msm_1&operation=files.list&operation=files.open&request_kind=terminal.create' +
        '&coverage_scope=server_request&outcome=failed&collection_complete=false&job_id=ajob_1' +
        '&thread_id=athr_1&attempt_id=42&interaction_id=aint_1',
    );
    expect(error).toBeNull();
    expect(selection).toEqual({
      run: 'run-1',
      measurement: 'msm_1',
      operation: ['files.list', 'files.open'],
      request_kind: ['terminal.create'],
      coverage_scope: ['server_request'],
      outcome: 'failed',
      collection_complete: false,
      job_id: 'ajob_1',
      thread_id: 'athr_1',
      attempt_id: '42',
      interaction_id: 'aint_1',
    });
  });

  it('refuses a parameter it cannot express instead of widening the read', () => {
    expect(selectionFromQuery('run=run-1&host=host-a').error).toBe('Unsupported filter: host.');
  });

  it('refuses an attempt id that is not a number rather than reading every attempt', () => {
    for (const value of ['latest', '-1', '1.5', '99999999999999999999']) {
      expect(selectionFromQuery(`attempt_id=${value}`).error).toMatch(/not an attempt number/);
    }
  });

  it('refuses a collection_complete that is neither true nor false', () => {
    expect(selectionFromQuery('collection_complete=maybe').error).toMatch(/not true or false/);
  });

  it('treats an empty parameter as absent rather than as a name', () => {
    expect(selectionFromQuery('run=&job_id=').selection).toEqual(EMPTY_SELECTION);
  });

  it('writes a canonical query, repeats as repeats, and false as a value', () => {
    expect(
      selectionQuery({
        ...EMPTY_SELECTION,
        operation: ['files.list', 'files.open'],
        collection_complete: false,
        run: 'run-1',
      }),
    ).toBe('run=run-1&collection_complete=false&operation=files.list&operation=files.open');
    expect(selectionHref(MEASUREMENTS_PATH, EMPTY_SELECTION)).toBe(MEASUREMENTS_PATH);
    expect(selectionHref('/agents/admin/measurements', { ...EMPTY_SELECTION, job_id: 'j' })).toBe(
      '/agents/admin/measurements?job_id=j',
    );
  });

  it('knows a link that names records from one that names a run', () => {
    expect(namesRecords(EMPTY_SELECTION)).toBe(false);
    expect(namesRecords({ ...EMPTY_SELECTION, run: 'run-1', operation: ['files.list'] })).toBe(
      false,
    );
    expect(namesRecords({ ...EMPTY_SELECTION, attempt_id: '42' })).toBe(true);
    expect(namesRecords({ ...EMPTY_SELECTION, interaction_id: 'aint_1' })).toBe(true);
  });

  it('keeps every filter that no view stands for visible, to be removed', () => {
    const filters = linkedFilters({
      ...EMPTY_SELECTION,
      operation: ['files.list'],
      job_id: 'ajob_1',
      attempt_id: '42',
      outcome: 'failed',
      collection_complete: false,
    });
    expect(filters.map(({ label, value }) => `${label} ${value}`)).toEqual([
      'Turn ajob_1',
      'Startup #42',
      'Result Failed',
      'Samples Partly measured only',
    ]);
    expect(filters[1].clear).toEqual({ attempt_id: null });
    expect(linkedFilters({ ...EMPTY_SELECTION, operation: ['files.list'] })).toEqual([]);
  });
});

describe('parseAttemptId', () => {
  it('reads an absent or blank attempt id as no attempt', () => {
    expect(parseAttemptId('')).toEqual({ attemptId: null, error: null });
    expect(parseAttemptId('  ')).toEqual({ attemptId: null, error: null });
  });

  it('reads a whole number, surrounding spaces trimmed', () => {
    expect(parseAttemptId(' 42 ')).toEqual({ attemptId: 42, error: null });
    expect(parseAttemptId('0')).toEqual({ attemptId: 0, error: null });
  });

  it('names the value it refuses', () => {
    expect(parseAttemptId(' latest ')).toEqual({
      attemptId: null,
      error: 'This link asks for attempt_id=latest, which is not an attempt number.',
    });
  });
});

describe('selection edge cases', () => {
  it('reads collection_complete=true as fully measured only', () => {
    expect(selectionFromQuery('collection_complete=true').selection.collection_complete).toBe(true);
  });

  it('names the first unsupported parameter', () => {
    expect(selectionFromQuery('host=a&region=b').error).toBe('Unsupported filter: host.');
  });

  it('drops an empty repeat instead of selecting an operation named ""', () => {
    expect(
      selectionFromQuery('operation=&operation=files.list&request_kind=').selection,
    ).toMatchObject({ operation: ['files.list'], request_kind: [] });
  });

  it('writes neither an empty value nor an empty repeat, and true as a value', () => {
    expect(
      selectionQuery({
        ...EMPTY_SELECTION,
        run: '',
        collection_complete: true,
        coverage_scope: ['', 'host_startup'],
      }),
    ).toBe('collection_complete=true&coverage_scope=host_startup');
    expect(selectionQuery(EMPTY_SELECTION)).toBe('');
  });

  it('counts a turn or a session alone as naming records', () => {
    expect(namesRecords({ ...EMPTY_SELECTION, job_id: 'ajob_1' })).toBe(true);
    expect(namesRecords({ ...EMPTY_SELECTION, thread_id: 'athr_1' })).toBe(true);
  });

  it('names every other filter, in a fixed order, each clearing only itself', () => {
    const filters = linkedFilters({
      ...EMPTY_SELECTION,
      interaction_id: 'aint_1',
      thread_id: 'athr_1',
      request_kind: ['terminal.list', 'terminal.create'],
      coverage_scope: ['server_request'],
      collection_complete: true,
    });
    expect(filters.map(({ label, value, clear }) => [label, value, clear])).toEqual([
      ['Task', 'athr_1', { thread_id: null }],
      ['Interaction', 'aint_1', { interaction_id: null }],
      ['Request', 'terminal.list, terminal.create', { request_kind: [] }],
      ['Scope', 'server_request', { coverage_scope: [] }],
      ['Samples', 'Fully measured only', { collection_complete: null }],
    ]);
  });

  it.each([
    ['several operations', ['files.list', 'files.open'], 'File listing, File opening'],
    ['one that is not listed', ['files.delete'], 'files.delete'],
  ])('names %s, for which there is no view', (_what, operation, value) => {
    expect(linkedFilters({ ...EMPTY_SELECTION, operation })).toEqual([
      { key: 'operation', label: 'Operation', value, clear: { operation: [] } },
    ]);
  });

  it('labels an outcome this page does not know as unrecognised', () => {
    expect(linkedFilters({ ...EMPTY_SELECTION, outcome: 'paused' })).toEqual([
      {
        key: 'outcome',
        label: 'Result',
        value: 'paused (unrecognised outcome)',
        clear: { outcome: null },
      },
    ]);
  });
});
