import type { Page } from '@playwright/test';

import { NOTHING_LOST, routeAdmin } from './adminTabFixtures';

const NOW = Date.UTC(2026, 11, 28, 14, 30);
/** So many minutes before the last sample. */
const before = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();

const dimensions = {
  boundary_version: 1,
  coverage_scope: 'server_request',
  startup_path: null as string | null,
  runtime_id: null as string | null,
  runtime_version: null as string | null,
  execution_profile: null as string | null,
};

function timing(
  operation: string,
  request_kind: string,
  [min_us, p50_us, p95_us, max_us]: number[],
  over: object = {},
  group: object = {},
) {
  return {
    group: { ...dimensions, operation, request_kind, ...group },
    sample_count: 312,
    eligible_count: 312,
    incomplete_count: 0,
    failed_count: 0,
    min_us,
    p50_us,
    p95_us,
    max_us,
    ...over,
  };
}

const STARTUP = {
  startup_path: 'cold',
  runtime_id: 'claude-code',
  runtime_version: '2.1.0',
  execution_profile: 'untrusted-kata-v1',
  coverage_scope: 'host_startup',
};

export const SUMMARY = {
  run_id: 'prun-2',
  groups: [
    timing(
      'attempt.startup',
      'attempt.startup',
      [4_120_000, 6_930_000, 16_340_000, 41_200_000],
      {
        sample_count: 86,
        eligible_count: 81,
        incomplete_count: 3,
        failed_count: 2,
      },
      STARTUP,
    ),
    timing('terminal.open', 'terminal.create', [81_000, 142_600, 388_000, 1_204_000]),
    timing('files.list', 'files.list', [900, 2_500, 9_000, 20_000]),
    timing('files.open', 'files.read', [1_100, 3_400, 12_800, 51_000]),
  ],
};

export function sample(index: number, over: object = {}) {
  return {
    ...dimensions,
    measurement_id: `msm_${index}`,
    interaction_id: `msm_${index}`,
    job_id: 'ajob_1',
    thread_id: 'thread_1',
    host_id: index % 2 ? 'runner-b' : 'runner-a',
    operation: 'files.list',
    request_kind: 'files.list',
    duration_us: 2_500 + index * 37,
    outcome: 'completed',
    collection_complete: true,
    observed_at: before(index * 7),
    received_at: before(index * 7),
    ...over,
  };
}

const STARTED = sample(1, {
  ...STARTUP,
  operation: 'attempt.startup',
  request_kind: 'attempt.startup',
  duration_us: 6_930_000,
});
const OPENED = sample(2, {
  operation: 'terminal.open',
  request_kind: 'terminal.create',
  interaction_id: 'aint_7',
  duration_us: 142_600,
  collection_complete: false,
});
const FAILED = sample(3, {
  operation: 'files.open',
  request_kind: 'files.read',
  outcome: 'failed',
});

export const SAMPLES = [
  sample(0),
  STARTED,
  OPENED,
  FAILED,
  ...Array.from({ length: 8 }, (_, index) => sample(index + 4)),
];

const stage = (name: string, start: number, length: number, over: object = {}) => ({
  stage: name,
  start_offset_us: start,
  duration_us: length,
  ...over,
});

const STAGES: Record<string, object[]> = {
  msm_1: [
    stage('attempt.claim', 0, 220_000),
    stage('sandbox.create', 220_000, 3_610_000, {
      children: [
        { stage: 'sandbox_manager.pull', duration_us: 1_200_000, source: 'sandbox_manager' },
        { stage: 'sandbox_manager.boot', duration_us: 2_300_000, source: 'sandbox_manager' },
      ],
    }),
    stage('workspace.clone', 3_830_000, 1_900_000),
    stage('agent.start', 6_010_000, 920_000),
  ],
};

function detail(row: ReturnType<typeof sample>) {
  const { coverage_scope, outcome, duration_us, collection_complete } = row;
  return {
    ...row,
    payload_hash: 'sha256:0f1e',
    record: {
      coverage_scope,
      outcome,
      duration_us,
      collection_complete,
      stages: STAGES[row.measurement_id] ?? [
        stage('resolve', 0, Math.round(duration_us * 0.2)),
        stage('read', Math.round(duration_us * 0.2), Math.round(duration_us * 0.8), {
          children: [
            { stage: 'sandbox_manager.fetch', duration_us: 1_800, source: 'sandbox_manager' },
          ],
        }),
      ],
    },
  };
}

const run = (index: number, host: string | null) => ({
  run_id: `prun-${index}`,
  operations: ['files.list'],
  target: host ? { host } : null,
  created_at: before((3 - index) * 1_440),
});
export const RUNS = { runs: [run(2, null), run(1, 'runner-a')], count: 2, limit: 50 };

const collection = {
  run_id: 'prun-2',
  operations: ['attempt.startup', 'terminal.open', 'files.list', 'files.open'],
  target: null,
  started_at: before(90),
  expires_at: null,
  stopped_at: null as string | null,
  stop_reason: null as string | null,
  seconds_remaining: 0,
};
export const OFF = {
  revision: 3,
  configured: true,
  status: 'off',
  run: null,
  run_active: false,
  last_stopped_run: { ...collection, stopped_at: before(30), stop_reason: 'stopped' },
  stored_samples: 0,
  sync_note: '',
  operations: {
    selectable: {
      sandbox_startup: ['attempt.startup'],
      terminal_open: ['terminal.open'],
      file_access: ['files.list', 'files.open'],
    },
  },
};
export const COLLECTING = {
  ...OFF,
  revision: 4,
  status: 'on',
  run: collection,
  run_active: true,
  last_stopped_run: null,
  stored_samples: 1_284,
};

/** What the page is answered, each to be replaced by a test. A status refuses the read. */
export interface Answers {
  control?: object | number;
  writer?: object;
  runs?: object | number;
  summary?: object | number;
  samples?: (asked: URLSearchParams) => object | number;
}

const matching = (asked: URLSearchParams) => {
  const kept = (name: 'operation' | 'request_kind' | 'coverage_scope') => {
    const wanted = asked.getAll(name);
    return (row: (typeof SAMPLES)[number]) => wanted.length === 0 || wanted.includes(row[name]);
  };
  const only = (name: 'outcome' | 'job_id' | 'thread_id' | 'interaction_id') => {
    const wanted = asked.get(name);
    return (row: (typeof SAMPLES)[number]) => wanted === null || wanted === row[name];
  };
  const tests = [
    kept('operation'),
    kept('request_kind'),
    kept('coverage_scope'),
    only('outcome'),
    only('job_id'),
    only('thread_id'),
    only('interaction_id'),
  ];
  const measurements = SAMPLES.filter((row) => tests.every((keeps) => keeps(row)));
  return { measurements, count: measurements.length, limit: 50, next_cursor: null };
};

/** Answers every read of the page to an administrator. Returns what the samples were asked. */
export async function routeMeasurements(
  page: Page,
  answers: Answers = {},
  ready: (path: string) => Promise<void> = async () => {},
): Promise<URLSearchParams[]> {
  const asked: URLSearchParams[] = [];
  await routeAdmin(page);
  await page.route(/\/api\/admin\/agent\/(measurement|profiling)/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const { pathname, searchParams } = new URL(route.request().url());
    const [, name, id, part] = pathname.split('/admin/agent')[1].split('/');
    const answer = () => {
      if (name === 'profiling-control') return answers.control ?? OFF;
      if (name === 'measurement-writer') return answers.writer ?? NOTHING_LOST;
      if (part === 'summary') return answers.summary ?? SUMMARY;
      if (name === 'profiling-runs') return answers.runs ?? RUNS;
      const row = SAMPLES.find(({ measurement_id }) => measurement_id === id);
      if (id) return row ? detail(row) : 404;
      asked.push(searchParams);
      return (answers.samples ?? matching)(searchParams);
    };
    const json = answer();
    await ready(part ?? (id ? 'sample' : name));
    await (
      typeof json === 'number'
        ? route.fulfill({ status: json, json: { detail: 'The database is away' } })
        : route.fulfill({ json })
    ).catch(() => undefined);
  });
  return asked;
}
