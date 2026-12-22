import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  listMeasurements,
  listProfilingRuns,
  measurementOperationsFor,
  startProfilingRun,
  summarizeProfilingRun,
  type ProfilingControlSnapshot,
} from './adminMeasurements';
import * as client from './client';

afterEach(() => vi.restoreAllMocks());

function stub() {
  return vi
    .spyOn(client, 'fetchWithAuth')
    .mockImplementation(
      async () => new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
    );
}

function urlOf(fetch: { mock: { calls: unknown[][] } }, call = 0): URL {
  return new URL(String(fetch.mock.calls[call][0]), 'https://agent.example');
}

function control(overrides: Partial<ProfilingControlSnapshot> = {}): ProfilingControlSnapshot {
  return {
    revision: 12,
    configured: true,
    status: 'off',
    run: null,
    run_active: false,
    last_stopped_run: null,
    stored_samples: 0,
    sync_note: 'the configuration reaches every process through a background sync',
    operations: {
      selectable: {
        sandbox_startup: ['attempt.startup'],
        terminal_open: ['terminal.open'],
        file_access: ['files.list', 'files.open'],
      },
    },
    ...overrides,
  };
}

describe('admin measurements client', () => {
  it('reads the catalogue with its page bound, and no cache', async () => {
    const fetch = stub();
    const controller = new AbortController();
    await listProfilingRuns({ limit: 25 }, controller.signal);

    const url = urlOf(fetch);
    expect(url.pathname).toBe('/admin/agent/profiling-runs');
    expect(url.searchParams.get('limit')).toBe('25');
    expect(fetch.mock.calls[0][1]).toEqual({ signal: controller.signal, cache: 'no-store' });
  });

  it('escapes an experiment id rather than pasting it into the path', async () => {
    const fetch = stub();
    await summarizeProfilingRun('run/one two');
    expect(String(fetch.mock.calls[0][0])).toBe(
      '/admin/agent/profiling-runs/run%2Fone%20two/summary',
    );
  });

  it('repeats every repeatable measurement filter', async () => {
    const fetch = stub();
    await listMeasurements({
      run_id: 'run-1',
      operation: ['files.list', 'files.open'],
      request_kind: ['terminal.create'],
      coverage_scope: ['server_request', 'host_startup'],
      outcome: 'completed',
      collection_complete: true,
      job_id: 'ajob_1',
      thread_id: 'athr_1',
      attempt_id: 42,
      interaction_id: 'aint_1',
      after: 'msm_9',
      limit: 50,
    });

    const url = urlOf(fetch);
    expect(url.pathname).toBe('/admin/agent/measurements');
    expect(url.searchParams.getAll('operation')).toEqual(['files.list', 'files.open']);
    expect(url.searchParams.getAll('request_kind')).toEqual(['terminal.create']);
    expect(url.searchParams.getAll('coverage_scope')).toEqual(['server_request', 'host_startup']);
    expect(url.searchParams.get('outcome')).toBe('completed');
    expect(url.searchParams.get('collection_complete')).toBe('true');
    expect(url.searchParams.get('job_id')).toBe('ajob_1');
    expect(url.searchParams.get('thread_id')).toBe('athr_1');
    expect(url.searchParams.get('attempt_id')).toBe('42');
    expect(url.searchParams.get('interaction_id')).toBe('aint_1');
    expect(url.searchParams.get('after')).toBe('msm_9');
    expect(url.searchParams.get('limit')).toBe('50');
  });

  it('sends attempt_id=0 and collection_complete=false rather than dropping them', async () => {
    const fetch = stub();
    await listMeasurements({ attempt_id: 0, collection_complete: false });
    const url = urlOf(fetch);
    expect(url.searchParams.get('attempt_id')).toBe('0');
    expect(url.searchParams.get('collection_complete')).toBe('false');
  });

  it('omits an empty or absent filter instead of sending an empty selector', async () => {
    const fetch = stub();
    await listMeasurements({ operation: [], request_kind: [''], outcome: '', job_id: undefined });
    const url = urlOf(fetch);
    expect(url.search).toBe('');
    expect(fetch.mock.calls[0][0]).toBe('/admin/agent/measurements');
  });

  it('posts a start command as JSON, echoing the revision it read, and no cache', async () => {
    const fetch = stub();
    const controller = new AbortController();
    const body = {
      request_id: 'req-1',
      expected_revision: 12,
      operations: ['attempt.startup', 'terminal.open'],
      target: { host: 'gpu-1' },
      duration_seconds: 600,
    };
    await startProfilingRun(body, controller.signal);

    expect(fetch.mock.calls[0][0]).toBe('/admin/agent/profiling-runs');
    expect(fetch.mock.calls[0][1]).toEqual({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
  });

  it('sends an all-hosts target as null rather than omitting the key', async () => {
    const fetch = stub();
    await startProfilingRun({
      request_id: 'req-1',
      expected_revision: 0,
      operations: ['files.open'],
      target: { host: null },
      duration_seconds: 60,
    });
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
      request_id: 'req-1',
      expected_revision: 0,
      operations: ['files.open'],
      target: { host: null },
      duration_seconds: 60,
    });
  });

  it('maps each checked group onto the root operation names the server offers', () => {
    const snapshot = control();
    expect(measurementOperationsFor(['sandbox_startup'], snapshot)).toEqual(['attempt.startup']);
    expect(measurementOperationsFor(['terminal_open', 'file_access'], snapshot)).toEqual([
      'terminal.open',
      'files.list',
      'files.open',
    ]);
    expect(measurementOperationsFor([], snapshot)).toEqual([]);
  });

  it('asks for nothing when the deployment offers nothing for a group', () => {
    const snapshot = control({
      operations: {
        selectable: { sandbox_startup: [], terminal_open: ['terminal.open'], file_access: [] },
      },
    });
    expect(measurementOperationsFor(['sandbox_startup', 'file_access'], snapshot)).toEqual([]);
    expect(measurementOperationsFor(['sandbox_startup', 'terminal_open'], snapshot)).toEqual([
      'terminal.open',
    ]);
  });

  it('names a shared operation once, in the order the groups were given', () => {
    const snapshot = control({
      operations: {
        selectable: {
          sandbox_startup: ['attempt.startup'],
          terminal_open: ['files.open'],
          file_access: ['files.open', 'files.list'],
        },
      },
    });
    expect(measurementOperationsFor(['file_access', 'terminal_open'], snapshot)).toEqual([
      'files.open',
      'files.list',
    ]);
  });
});
