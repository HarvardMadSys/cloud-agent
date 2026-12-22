// What the control plane answers for Settings > Usage, for browser fixtures: a
// week of model usage and container time, and three tasks in the context
// insights, one of them archived with a long title.

import { type Page } from '@playwright/test';

const GIB = 1024 ** 3;
const DAYS = [
  '2026-12-10',
  '2026-12-11',
  '2026-12-12',
  '2026-12-13',
  '2026-12-14',
  '2026-12-15',
  '2026-12-16',
];
const NOW = '2026-12-16T18:00:00Z';
const PERIOD = {
  preset: '7d',
  since: `${DAYS[0]}T00:00:00Z`,
  until: NOW,
  day_timezone: 'UTC',
  bucket: 'day',
  first_record_at: null,
};

function aggregate(runs: number) {
  return {
    run_count: runs,
    attempt_count: runs,
    totals: {
      calls: runs * 20,
      tokens_in: runs * 940_000,
      tokens_out: runs * 6_000,
      cache_read: runs * 800_000,
      cache_write: 0,
      reasoning: runs * 1_500,
      spent_usd: null,
    },
    unknown_rows: null,
    estimated_calls: 0,
    oldest_queried_at: null,
    runs_with_snapshot: runs,
    missing_attempts: 0,
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    refreshing_runs: 0,
  };
}

/** A day, ending at midnight or, for the last one, now. */
const span = (date: string, index: number) => ({
  date,
  since: `${date}T00:00:00Z`,
  until: DAYS[index + 1] ? `${DAYS[index + 1]}T00:00:00Z` : NOW,
});

function time(share: number) {
  return {
    running_seconds: 30_000 * share,
    measured_seconds: 30_000 * share,
    cpu_core_seconds: 396 * share,
    memory_byte_seconds: 1_620 * share * GIB,
  };
}

function composition(recorded: number) {
  return {
    recorded: {
      basis: 'chars_cjk_v1',
      categories: [
        { key: 'tool_results', tokens: Math.round(recorded * 0.7) },
        { key: 'user_messages', tokens: Math.round(recorded * 0.3) },
      ],
      total_tokens: recorded,
      turns: 4,
      turns_profiled: 4,
      turns_truncated: 0,
    },
    provider: {
      requests: 20,
      prompt_tokens: 940_000,
      cache_read_tokens: 800_000,
      cache_write_tokens: 0,
      output_tokens: 6_000,
      output_unreported: 0,
      subagent_requests: 0,
      subagent_prompt_tokens: 0,
      subagent_output_tokens: 0,
    },
  };
}

function task(id: string, title: string, overrides: Record<string, unknown> = {}) {
  return {
    thread_id: id,
    title,
    repo: 'example-org/research-notebooks',
    archived: false,
    latest_job_id: `${id}-latest`,
    turns: 4,
    first_turn_at: '2026-12-14T09:00:00Z',
    last_turn_at: '2026-12-16T00:00:00Z',
    runtimes: ['claude-code'],
    models: ['claude-sonnet-4-5'],
    attempts: 4,
    attempts_profiled: 4,
    main_requests: 1_284,
    subagent_requests: 0,
    peak_prompt_tokens: 148_200,
    latest_prompt_tokens: 131_400,
    latest_observed_at: '2026-12-16T00:00:00Z',
    context_window: 200_000,
    compactions: 2,
    usage: aggregate(2),
    composition: composition(568),
    ...overrides,
  };
}

const TASKS = [
  task('task-a', 'Compare the two samplers on the held-out set'),
  task('task-b', 'Rewrite the ingestion job so a partial upload can be resumed after a restart', {
    archived: true,
    composition: composition(184_000),
    context_window: null,
  }),
  task('task-c', 'Hello', {
    repo: null,
    attempts_profiled: 2,
    peak_prompt_tokens: 9_100,
    latest_prompt_tokens: 9_100,
  }),
];

const insights = {
  period: PERIOD,
  sort: 'recent',
  time_basis: 'job_created_at',
  generated_at: NOW,
  summary: {
    conversations: TASKS.length,
    conversations_observed: TASKS.length,
    turns: 12,
    main_requests: 3_852,
    subagent_requests: 0,
    compactions: 6,
    peak_prompt_tokens: 148_200,
    peak_thread_id: 'task-a',
    deleted_conversation_runs: 0,
  },
  profiling: { pending_attempts: 0, pending_capped: false, refreshed: 0, complete: true },
  conversations: TASKS,
  next_cursor: null,
  filters: { q: '', repo: null, temporary: false, day: null },
  activity: DAYS.map((day, index) => ({
    day,
    turns: index + 1,
    conversations: 1,
    main_requests: 20,
    compactions: 0,
    peak_prompt_tokens: 9_000,
    prompt_tokens: 18_000,
  })),
  projects: [],
  composition: composition(185_136),
};

/** A page of containers: two running, the rest stopped. */
const CONTAINERS = Array.from({ length: 6 }, (_, index) => {
  const running = index < 2;
  return {
    id: `asbx_${index}`,
    state: running ? 'running' : 'stopped',
    repo: 'example-org/research-notebooks',
    chats: [{ job_id: `job-${index}`, title: `Fixture task ${index + 1}`, archived: false }],
    chat_count: 1,
    cpu_limit_cores: 2,
    memory_limit_bytes: 4 * GIB,
    reading: running ? { cpu_cores: 0.4, memory_bytes: GIB, stale: false } : null,
    last_activity_at: '2026-12-16T12:00:00Z',
    idle_deadline: running ? '2026-12-16T18:30:00Z' : null,
  };
});

export type UsageRead = 'containers' | 'tokens' | 'resources' | 'context';
type UsageAnswers = Record<UsageRead, Record<string, unknown>>;

const HISTORY = {
  since: PERIOD.since,
  until: NOW,
  day_timezone: 'UTC',
  generated_at: NOW,
  period: PERIOD,
};

/** The week above, with no container left. */
const USED: UsageAnswers = {
  containers: {
    observed_at: NOW,
    counts: {},
    total_count: 0,
    current: { cpu_cores: 0, memory_bytes: 0, measured: 0, unmeasured: 0 },
    containers: [],
    next_cursor: null,
  },
  tokens: {
    ...HISTORY,
    time_basis: 'job_created_at',
    summary: aggregate(28),
    days: DAYS.map((day, index) => ({ ...span(day, index), usage: aggregate(index + 1) })),
    by_model: {
      group_count: 1,
      groups: [{ key: 'claude-sonnet-4-5', usage: aggregate(28) }],
      other: null,
    },
    batches: 1,
  },
  resources: {
    ...HISTORY,
    totals: time(1),
    days: DAYS.map((day, index) => ({ ...span(day, index), ...time((index + 1) / 28) })),
  },
  context: insights,
};

/** The same week, with six containers. */
export const BUSY_ACCOUNT: UsageAnswers = {
  ...USED,
  containers: {
    ...USED.containers,
    counts: { running: 2, stopped: 4 },
    total_count: CONTAINERS.length,
    current: { cpu_cores: 0.8, memory_bytes: 2 * GIB, measured: 2, unmeasured: 0 },
    containers: CONTAINERS,
  },
};

const NO_USAGE = { ...aggregate(0), totals: { ...aggregate(0).totals, reasoning: null } };

/** An account that has run nothing. The server still sends every day of the range. */
export const NEW_ACCOUNT: UsageAnswers = {
  containers: USED.containers,
  tokens: {
    ...USED.tokens,
    summary: NO_USAGE,
    days: DAYS.map((day, index) => ({ ...span(day, index), usage: NO_USAGE })),
    by_model: { group_count: 0, groups: [], other: null },
  },
  resources: {
    ...USED.resources,
    totals: time(0),
    days: DAYS.map((day, index) => ({ ...span(day, index), ...time(0) })),
  },
  context: {
    ...insights,
    summary: {
      ...insights.summary,
      conversations: 0,
      conversations_observed: 0,
      turns: 0,
      main_requests: 0,
      compactions: 0,
      peak_prompt_tokens: null,
      peak_thread_id: null,
    },
    conversations: [],
    activity: [],
    composition: composition(0),
  },
};

/**
 * Answers every read of the page's three sections, each once `ready` lets it, which is at once
 * unless given.
 */
export async function routeOwnerUsage(
  page: Page,
  answers: UsageAnswers = USED,
  ready: (read: UsageRead) => Promise<void> = async () => {},
) {
  await page.route('**/v1/agent/usage/*', async (route) => {
    const read = new URL(route.request().url()).pathname.split('/').pop() as UsageRead;
    await ready(read);
    await route.fulfill({ json: answers[read] });
  });
}
