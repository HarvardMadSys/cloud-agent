// @vitest-environment node
import { describe, expect, it } from 'vitest';

import {
  EMPTY_SELECTION,
  MEASUREMENTS_PATH,
  filterChips,
  namesRecords,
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

  it('opens an old paged link at its first page instead of failing', () => {
    // A cursor is a position, not a filter: dropping it widens nothing.
    const { selection, error } = selectionFromQuery('run=run-1&after=msm_9');
    expect(error).toBeNull();
    expect(selectionQuery(selection)).toBe('run=run-1');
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

  it('keeps every filter the menu does not show visible as a removable chip', () => {
    const chips = filterChips({
      ...EMPTY_SELECTION,
      operation: ['files.list'],
      job_id: 'ajob_1',
      attempt_id: '42',
      outcome: 'failed',
      collection_complete: false,
    });
    expect(chips.map((chip) => chip.label)).toEqual([
      'Turn ajob_1',
      'Startup #42',
      'Result Failed',
      'Partly measured only',
    ]);
    expect(chips[1].clear).toEqual({ attempt_id: null });
    // The operation has its own menu, so it is not a chip as well.
    expect(filterChips({ ...EMPTY_SELECTION, operation: ['files.list'] })).toEqual([]);
  });
});
