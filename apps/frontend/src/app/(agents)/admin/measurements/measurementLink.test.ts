// @vitest-environment node
import { describe, expect, it } from 'vitest';

import {
  linkedTo,
  linkFromQuery,
  openRow,
  queryFromLink,
  startupHref,
  type MeasurementLink,
} from './measurementLink';
import { EMPTY_SELECTION } from './selection';
import { NO_STARTUP_SELECTION } from './startups/startupSelection';

const again = (query: string) => queryFromLink(linkFromQuery(query));

describe('the address of the two views', () => {
  it('opens Startup without parameters', () => {
    const link: MeasurementLink = {
      view: 'startup',
      startups: NO_STARTUP_SELECTION,
      samples: EMPTY_SELECTION,
      error: null,
    };
    expect(linkFromQuery('')).toEqual(link);
    expect(queryFromLink(link)).toBe('');
  });

  it.each([
    'run=run-1',
    'measurement=msm_1',
    'operation=attempt.startup',
    'operation=files.list&operation=files.open',
    'request_kind=files.read',
    'coverage_scope=host_startup',
    'outcome=failed',
    'collection_complete=false',
    'job_id=ajob_1',
    'thread_id=thread_1',
    'attempt_id=12',
    'interaction_id=aint_7',
  ])('opens the other view for %s, and keeps the address', (query) => {
    expect(linkFromQuery(query)).toMatchObject({ view: 'samples', error: null });
    expect(again(query)).toBe(query);
  });

  it('names the other view where nothing else in the address does', () => {
    expect(linkFromQuery('view=samples')).toMatchObject({
      view: 'samples',
      samples: EMPTY_SELECTION,
      error: null,
    });
    expect(again('view=samples')).toBe('view=samples');
    expect(again('view=samples&run=run-1')).toBe('run=run-1');
  });

  it('reads and writes every parameter of Startup', () => {
    const query =
      'days=30&agent=codex&version=0.98.0&profile=untrusted-kata-v1&path=new_group' +
      '&server=runner-a&turn=ajob_1&task=thread_1&state=failed&startup=12';
    const link = linkFromQuery(query);
    expect(link).toMatchObject({ view: 'startup', error: null });
    expect(link.startups).toEqual({
      days: 30,
      since: null,
      until: null,
      agent: 'codex',
      version: '0.98.0',
      profile: 'untrusted-kata-v1',
      path: 'new_group',
      server: 'runner-a',
      turn: 'ajob_1',
      task: 'thread_1',
      state: 'failed',
      startup: 12,
    });
    expect(again(query)).toBe(query);
    expect(again('days=7&agent=')).toBe('');
  });

  it('reads a period between two instants', () => {
    const query = 'since=2026-12-20T00%3A00%3A00Z&until=2026-12-21T00%3A00%3A00Z';
    expect(linkFromQuery(query).startups).toMatchObject({
      days: null,
      since: '2026-12-20T00:00:00Z',
      until: '2026-12-21T00:00:00Z',
    });
    expect(again(query)).toBe(query);
  });

  it.each([
    ['host=runner-a', 'startup', 'Unsupported filter: host.'],
    ['view=timings', 'startup', 'This page has no view timings.'],
    ['days=3', 'startup', 'This link has an unsupported period.'],
    ['days=7&since=2026-12-20', 'startup', 'This link has an unsupported period.'],
    ['since=2026-12-20', 'startup', 'This link is missing one end of its period.'],
    ['since=2026-12-21&until=2026-12-20', 'startup', 'This link has an empty or inverted period.'],
    ['state=paused', 'startup', 'This link asks for state=paused, which no startup has.'],
    ['startup=x1', 'startup', 'This link asks for startup=x1, which is not the number of a run.'],
    // One of each view, where the older one decides.
    ['run=run-1&days=30', 'samples', 'Unsupported filter: days.'],
    ['view=samples&path=new_group', 'samples', 'Unsupported filter: path.'],
  ])('refuses %s and leaves it in the address bar', (query, view, error) => {
    expect(linkFromQuery(query)).toMatchObject({ view, error });
    expect(again(query)).toBeNull();
  });

  it('says which row is open and what a link held the list to', () => {
    expect(openRow(linkFromQuery('startup=12'))).toBe('12');
    expect(openRow(linkFromQuery('measurement=msm_1'))).toBe('msm_1');
    expect(openRow(linkFromQuery('days=30'))).toBeNull();
    expect(linkedTo(linkFromQuery('turn=ajob_1'))).toEqual(['ajob_1']);
    expect(linkedTo(linkFromQuery('interaction_id=aint_7'))).toEqual(['aint_7']);
    expect(linkedTo(linkFromQuery('agent=codex'))).toEqual([]);
  });

  it('links to one startup among those of its turn', () => {
    const href = startupHref('ajob_1', 12);
    expect(href).toBe('/admin/measurements?turn=ajob_1&startup=12');
    expect(linkFromQuery(href.split('?')[1])).toMatchObject({
      view: 'startup',
      startups: { turn: 'ajob_1', startup: 12 },
    });
  });
});
