// What the control plane says of how turns started, for unit and browser tests.

import type { AdminAttemptTrajectory } from '@/lib/api/adminRuns';
import type {
  AdminStartup,
  AdminStartupGroup,
  AdminStartupList,
  AdminStartupStage,
  AdminStartupSummary,
} from '@/lib/api/adminStartups';
import type { Span } from '@/lib/api/agents/spans';
import { attemptTrajectory } from '@/test/trajectories';

export const UNTIL = '2026-12-28T14:30:00Z';
const HOUR = 3_600_000;
const before = (hours: number) => new Date(Date.parse(UNTIL) - hours * HOUR).toISOString();

/** The startup of run `attempt_id`, which ended well. */
export function startupOf(attempt_id: number, over: Partial<AdminStartup> = {}): AdminStartup {
  return {
    attempt_id,
    attempt_no: 1,
    job_id: `ajob_${attempt_id}`,
    turn_no: 3,
    thread_id: 'thread_1',
    host: 'runner-a',
    physical_host: 'atlas',
    runtime: 'claude-code',
    runtime_version: '2.1.0',
    execution_profile: 'untrusted-kata-v1',
    path: 'new_group',
    container_action: 'create',
    resident_action: 'new',
    workspace_action: 'prepare',
    started_at: before(attempt_id),
    duration_ms: 6_930,
    state: 'done',
    ...over,
  };
}

/** One of each standing, newest first, and then those that were quick. */
export const STARTUPS: AdminStartup[] = [
  startupOf(1, { state: 'open', duration_ms: null, path: null, container_action: null }),
  startupOf(2),
  startupOf(3, {
    path: 'reuse_live',
    container_action: 'reuse',
    resident_action: 'reuse',
    workspace_action: 'reuse',
    duration_ms: 412,
  }),
  startupOf(4, { state: 'failed', duration_ms: 31_200, turn_no: 1 }),
  startupOf(5, { state: 'lost', duration_ms: null, attempt_no: 1, job_id: 'ajob_6' }),
  startupOf(6, { attempt_no: 2, runtime: 'codex', runtime_version: '0.98.0' }),
  startupOf(7, { state: 'stopped', duration_ms: 1_840, host: null, physical_host: null }),
  startupOf(8, { path: 'a_newer_path', runtime_version: null, host: 'runner-b' }),
  ...Array.from({ length: 8 }, (_, index) =>
    startupOf(index + 9, { path: 'reuse_live', duration_ms: 380 + index * 21 }),
  ),
];

export function startupPage(over: Partial<AdminStartupList> = {}): AdminStartupList {
  return { startups: STARTUPS, since: before(168), until: UNTIL, next_cursor: null, ...over };
}

export function startupGroup(over: Partial<AdminStartupGroup> = {}): AdminStartupGroup {
  return {
    runtime: 'claude-code',
    runtime_version: '2.1.0',
    execution_profile: 'untrusted-kata-v1',
    path: 'new_group',
    count: 86,
    failed: 2,
    min_ms: 4_120,
    p50_ms: 6_930,
    p95_ms: 16_340,
    max_ms: 41_200,
    ...over,
  };
}

const quick = { failed: 0, min_ms: 180, p50_ms: 412, p95_ms: 1_390, max_ms: 6_210 };
const GROUPS: AdminStartupGroup[] = [
  startupGroup({ path: 'reuse_live', count: 1_204, ...quick }),
  startupGroup({
    runtime: 'codex',
    runtime_version: '0.98.0',
    path: 'reuse_live',
    count: 310,
    ...quick,
  }),
  startupGroup(),
  startupGroup({ path: 'resume_running', count: 41, failed: 0, min_ms: 1_980, p50_ms: 3_020.5 }),
  startupGroup({
    path: null,
    count: 3,
    failed: 3,
    min_ms: null,
    p50_ms: null,
    p95_ms: null,
    max_ms: null,
  }),
];

/** A stage that `count` startups had: half were as fast as `p50_ms`, and 95% as `p95_ms`. */
export function startupStage(
  name: string | null,
  [count, p50_ms, p95_ms]: [number, number | null, number | null],
  over: Partial<AdminStartupStage> = {},
): AdminStartupStage {
  return { name, part: 'runner', within: null, count, failed: 0, p50_ms, p95_ms, ...over };
}

const byManager = (within: string) => ({ part: 'sandbox_manager', within }) as const;

const STAGES: AdminStartupStage[] = [
  startupStage('claim', [1_644, 8, 31]),
  startupStage('clone', [127, 1_910, 9_420], { failed: 1 }),
  startupStage('preflight', [1_644, 14, 60]),
  startupStage('handover', [1_644, 3, 9]),
  startupStage('validate', [1_644, 2, 4]),
  startupStage('reserve', [1_641, 11, 42]),
  startupStage('supervisor_acquire', [1_641, 96, 4_310], { failed: 2 }),
  startupStage('host_rules', [127, 210, 640], byManager('supervisor_acquire')),
  startupStage('container_create', [127, 890, 2_100], byManager('supervisor_acquire')),
  startupStage('container_start', [127, 1_460, 3_870], byManager('supervisor_acquire')),
  startupStage('checkout', [127, 340, 1_220]),
  startupStage('source_wait', [98, 720, 6_900]),
  startupStage('environment', [41, 12_400, 88_000]),
  startupStage('resident_start', [168, 1_130, 2_940]),
  startupStage('cli_spawn', [168, 640, 1_710], byManager('resident_start')),
  startupStage('a_newer_stage', [168, 5, 11]),
  startupStage('prompt_dispatch', [1_639, 21, 74]),
];

export const TOTALS: AdminStartupSummary['startups'] = {
  count: 1_644,
  done: 1_631,
  failed: 5,
  stopped: 4,
  lost: 3,
  open: 1,
  min_ms: 180,
  p50_ms: 438.5,
  p95_ms: 8_240,
  max_ms: 41_200,
};

/** A period with many startups, all of it after stages were first recorded. */
export function startupSummary(over: Partial<AdminStartupSummary> = {}): AdminStartupSummary {
  return {
    since: before(168),
    until: UNTIL,
    recorded_since: before(2_000),
    attempts: 1_646,
    never_started: 2,
    startups: TOTALS,
    groups: GROUPS,
    stages_one_in: 1,
    stages: STAGES,
    ...over,
  };
}

const NONE: AdminStartupSummary['startups'] = {
  ...{ count: 0, done: 0, failed: 0, stopped: 0, lost: 0, open: 0 },
  ...{ min_ms: null, p50_ms: null, p95_ms: null, max_ms: null },
};

/** A period in which no turn started. */
export function noStartups(over: Partial<AdminStartupSummary> = {}): AdminStartupSummary {
  const nothing = { startups: NONE, groups: [], stages: [], attempts: 0, never_started: 0 };
  return startupSummary({ ...nothing, ...over });
}

const BEGAN = Date.parse(before(2));

/** A stage that began `at` milliseconds into the startup and took `length`. */
export function stageSpan(
  no: number,
  name: string,
  [at, length]: [number | null, number | null],
  over: Partial<Span> = {},
): Span {
  return {
    no,
    kind: 'stage',
    name,
    parent: 1,
    agent: null,
    state: 'done',
    started_at: at === null ? null : new Date(BEGAN + at).toISOString(),
    duration_ms: length,
    clock: 'exact',
    facts: {},
    ...over,
  };
}

/** The startup of a run and its stages: the clone runs beside those from `preflight` on. */
export const SPANS: Span[] = [
  stageSpan(0, 'attempt', [0, 40_000], { kind: 'attempt', name: null, parent: 0 }),
  stageSpan(1, 'startup', [0, 6_930], {
    parent: 0,
    facts: {
      startup_path: 'new_group',
      container_action: 'create',
      resident_action: 'new',
      workspace_action: 'prepare',
    },
  }),
  stageSpan(2, 'claim', [0, 12]),
  stageSpan(3, 'clone', [14, 2_210]),
  stageSpan(4, 'preflight', [14, 40]),
  stageSpan(5, 'reserve', [60, 14]),
  stageSpan(6, 'supervisor_acquire', [80, 3_240]),
  stageSpan(7, 'host_rules', [95, 220], { parent: 6 }),
  stageSpan(8, 'container_create', [320, 930], { parent: 6 }),
  stageSpan(9, 'container_start', [1_260, 2_010], { parent: 6 }),
  stageSpan(10, 'checkout', [3_330, 410]),
  stageSpan(11, 'a_newer_stage', [3_750, 90]),
  stageSpan(12, 'resident_start', [4_400, 1_980]),
  stageSpan(13, 'cli_spawn', [4_440, 1_120], { parent: 12 }),
  stageSpan(14, 'prompt_dispatch', [6_390, 540]),
];

export function startupTrajectory(
  attempt_id: number,
  spans: Span[] = SPANS,
  /** Of the run. */
  status = 'finished',
): AdminAttemptTrajectory {
  return { ...attemptTrajectory(attempt_id, { spans, status }), member_window: null };
}
