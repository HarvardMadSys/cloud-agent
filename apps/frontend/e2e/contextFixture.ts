// A long conversation's Context data: several runs, a compaction part way, and a measured prefix.
import type { Page } from '@playwright/test';

export const WINDOW = 200_000;
export const KEYS = [
  'user',
  'inject',
  'skill',
  'summary',
  'assistant',
  'reasoning',
  'tool_calls',
  'tool_results',
];
/** Requests in each run; the agent compacted before `COMPACTED`. */
const RUNS = [9, 14, 11, 16, 12];
export const COMPACTED = 37;
const SYSTEM = 9_400;
const TOOLS = 14_800;

const at = (minute: number) => new Date(Date.UTC(2026, 9, 17, 0, minute)).toISOString();

/** A repeatable spread between 0 and 1. */
const spread = (seed: number) => {
  const value = Math.sin(seed * 12.9898) * 43_758.5453;
  return value - Math.floor(value);
};

function requests() {
  const made = [];
  let index = 0;
  let cats = [0, 3_100, 2_400, 0, 0, 0, 0, 0];
  let before: number | null = null;
  for (const [run, count] of RUNS.entries()) {
    for (let step = 0; step < count; step += 1) {
      const compacted = index === COMPACTED;
      if (compacted) cats = [900, 3_100, 2_400, 6_800, 600, 0, 900, 4_200];
      if (step === 0) cats[0] += 380 + Math.round(spread(index) * 900);
      if (step > 0 && !compacted) {
        cats[4] += 120 + Math.round(spread(index + 1) * 420);
        cats[5] += 240 + Math.round(spread(index + 2) * 900);
        cats[6] += 160 + Math.round(spread(index + 3) * 380);
        cats[7] += 500 + Math.round(spread(index + 4) ** 3 * 9_000);
      }
      const itemized = cats.reduce((sum, value) => sum + value, 0);
      const prompt = itemized + SYSTEM + TOOLS + Math.round(itemized * 0.05);
      const read = step === 0 && index > 0 ? SYSTEM + TOOLS : Math.round((before ?? 0) * 0.98);
      const cached = compacted ? SYSTEM + TOOLS : Math.min(read, prompt - 400);
      made.push({
        index,
        job_id: 'source',
        turn_no: run + 1,
        attempt_id: run + 1,
        seq: index + 1,
        event_id: 1_000 + index,
        at: at(index),
        prompt_tokens: prompt,
        cache_read_tokens: cached,
        cache_write_tokens: Math.round((prompt - cached) * 0.8),
        uncached_input_tokens: prompt - cached - Math.round((prompt - cached) * 0.8),
        output_tokens: 180 + Math.round(spread(index + 9) * 1_600),
        context_window: WINDOW,
        model: 'claude-opus-4-6',
        delta_tokens: before === null ? null : prompt - before,
        after_compaction: compacted,
        categories: [...cats],
        step_ms: 2_000 + Math.round(spread(index + 5) ** 2 * 38_000),
        usage_id: `r${index}`,
      });
      before = prompt;
      index += 1;
    }
  }
  return made;
}

export const REQUESTS = requests();

export function contextView(overrides: Record<string, unknown> = {}) {
  const latest = REQUESTS[REQUESTS.length - 1];
  const peak = REQUESTS.reduce((most, one) =>
    one.prompt_tokens > most.prompt_tokens ? one : most,
  );
  const compaction = REQUESTS[COMPACTED];
  const totals = KEYS.map((key, k) => ({
    key,
    tokens: REQUESTS[COMPACTED - 1].categories[k] + latest.categories[k],
    items: 12 + k * 9,
  }));
  return {
    thread_id: 'thread-source',
    generated_at: at(REQUESTS.length + 3),
    latest: { point: latest, compacted_after: false, turn_active: false },
    peak,
    turns: RUNS.map((count) => ({ state: 'succeeded', requests: count })),
    requests: REQUESTS,
    compactions: [
      {
        job_id: 'source',
        turn_no: compaction.turn_no,
        attempt_id: compaction.attempt_id,
        seq: compaction.seq,
        event_id: compaction.event_id,
        at: compaction.at,
        source: 'claude_code',
        trigger: 'auto',
        pre_tokens: REQUESTS[COMPACTED - 1].prompt_tokens,
        post_tokens: compaction.prompt_tokens,
        completed: true,
        observed_before: REQUESTS[COMPACTED - 1].prompt_tokens,
        observed_after: compaction.prompt_tokens,
      },
    ],
    coverage: {
      attempts_observed: RUNS.length,
      main_requests: REQUESTS.length,
      subagent_requests: 7,
    },
    category_keys: KEYS,
    tokens: {
      recorded: totals,
      recorded_total: totals.reduce((sum, one) => sum + one.tokens, 0),
      not_recorded: [],
      turns_read: RUNS.length,
      turns: RUNS.length,
      truncated: false,
    },
    events: [
      {
        kind: 'injection',
        source: 'platform_memory',
        label: 'Project memories',
        names: ['conventions', 'deploy-notes'],
        items: 2,
        job_id: 'source',
        turn_no: 1,
        attempt_id: 1,
        seq: 1,
        event_id: 1_000,
        at: at(0),
        chars: 7_200,
        tokens: 1_800,
        tokens_basis: 'estimate',
        before_tokens: null,
        after_tokens: null,
        from_value: null,
        to_value: null,
        superseded: false,
        copied: false,
      },
      {
        kind: 'compaction',
        source: 'claude_code',
        label: 'auto',
        names: [],
        items: null,
        job_id: 'source',
        turn_no: compaction.turn_no,
        attempt_id: compaction.attempt_id,
        seq: compaction.seq,
        event_id: compaction.event_id,
        at: compaction.at,
        chars: null,
        tokens: null,
        tokens_basis: 'cli',
        before_tokens: REQUESTS[COMPACTED - 1].prompt_tokens,
        after_tokens: compaction.prompt_tokens,
        from_value: null,
        to_value: null,
        superseded: false,
        copied: false,
      },
    ],
    event_counts: { injection: 1, compaction: 1, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    ...overrides,
  };
}

const RECONSTRUCTED: Record<string, string> = {
  user: 'user_messages',
  inject: 'injected',
  skill: 'skills',
  summary: 'compaction_summary',
};
const LABELS: Record<string, string[]> = {
  user_messages: ['Prompt'],
  injected: ['Project memories', 'Attached files'],
  skills: ['test-runner', 'release-notes'],
  compaction_summary: ['Summary of runs 1 to 3'],
  assistant: ['Answer'],
  reasoning: ['Thinking'],
  tool_calls: ['Bash', 'Read', 'Edit', 'Grep'],
  tool_results: [
    'Bash: pytest -q',
    'Read: app/checkout.py',
    'Grep: apply_discounts',
    'Read: app/pricing.py',
  ],
};

export function composition(index: number) {
  const request = REQUESTS[index];
  const first = index >= COMPACTED ? COMPACTED : 0;
  const entries: Record<string, unknown>[] = [];
  const categories = KEYS.flatMap((key, k) => {
    const name = RECONSTRUCTED[key] ?? key;
    const tokens = request.categories[k];
    if (tokens <= 0) return [];
    const start = entries.length;
    let left = tokens;
    for (let i = first; i <= index && left > 0; i += 1) {
      const grown = REQUESTS[i].categories[k] - (i > first ? REQUESTS[i - 1].categories[k] : 0);
      if (grown <= 0) continue;
      const labels = LABELS[name];
      entries.push({
        category: name,
        label: labels[i % labels.length],
        event_id: 5_000 + i * 10 + k,
        job_id: 'source',
        turn_no: REQUESTS[i].turn_no,
        tokens: Math.min(grown, left),
        truncated: grown > 9_000,
        preview:
          'FAILED tests/test_checkout.py::test_empty_cart - ZeroDivisionError: division by zero',
      });
      left -= grown;
    }
    const count = entries.length - start;
    return [{ key: name, entries: count, chars: tokens * 4, tokens, truncated_entries: 0 }];
  });
  // By size, as the server lists them.
  entries.sort((a, b) => Number(b.tokens) - Number(a.tokens));
  return {
    request,
    runtime: 'claude_code',
    native: null,
    native_relation: null,
    native_status: 'not_collected',
    prefix: {
      system_chars: SYSTEM * 4,
      system_tokens: SYSTEM,
      system_parts: 3,
      tool_count: 24,
      tool_tokens: TOOLS,
      tools: ['Bash', 'mcp__github__create_pull_request', 'Edit', 'Read', 'Grep', 'WebFetch'].map(
        (label, i) => ({ label, tokens: 2_600 - i * 340 }),
      ),
      tools_omitted: 18,
      other_prefixes: 2,
    },
    platform: [],
    reconstructed: {
      categories,
      entries,
      entries_omitted: 0,
      boundary: index >= COMPACTED ? { turn_no: 4 } : null,
      excluded: {},
      copied_turns: 0,
      events_capped: false,
    },
  };
}

const TIMING_KINDS = ['reasoning', 'toolarg', 'tools', 'text', 'unsplit'] as const;

export function timing() {
  const segments = [];
  const totals: Record<string, number> = {
    reasoning: 0,
    text: 0,
    toolarg: 0,
    tools: 0,
    unsplit: 0,
  };
  let start = 0;
  for (let i = 0; i < 150; i += 1) {
    const kind = TIMING_KINDS[i % TIMING_KINDS.length];
    const ms = 1_500 + Math.round(spread(i) ** 2 * (kind === 'tools' ? 42_000 : 11_000));
    segments.push({ kind, start_ms: start, end_ms: start + ms });
    totals[kind] += ms;
    start += ms;
  }
  return {
    active_ms: start,
    totals,
    executions: RUNS.length,
    tool_calls: 57,
    tool_calls_unpaired: 0,
    blocks: { thinking: 30, text: 30, tool_use: 30 },
    segments,
    segments_merged: false,
  };
}

export function stats() {
  const sum = (pick: (one: (typeof REQUESTS)[number]) => number) =>
    REQUESTS.reduce((total, one) => total + pick(one), 0);
  const read = sum((one) => one.cache_read_tokens);
  const write = sum((one) => one.cache_write_tokens);
  const uncached = sum((one) => one.uncached_input_tokens);
  return {
    thread_id: 'thread-source',
    turns: RUNS.length,
    tool_calls: 57,
    failed_tool_calls: 3,
    wall_seconds: 1_380,
    model_seconds: 720,
    tool_seconds: 480,
    first_output_seconds: 3.4,
    input_tokens: uncached,
    output_tokens: sum((one) => one.output_tokens),
    cache_read_tokens: read,
    cache_write_tokens: write,
    uncached_input_tokens: uncached,
    cache_hit_ratio: read / (read + write + uncached),
    output_tokens_per_second: 71.6,
    tokens_source: 'runtime',
  };
}

/** Each stored item of a request, in order: the DNA view's bands. */
function dna(from: number, to: number) {
  return {
    requests: REQUESTS.slice(from, to + 1).map((request) => ({
      index: request.index,
      items: composition(request.index).reconstructed.entries.map((entry) => [
        `e${entry.event_id}`,
        entry.category,
        entry.tokens,
      ]),
      folded_tokens: 0,
    })),
  };
}

/** One attempt with its length, so that the runs' Elapsed is known. */
function telemetry() {
  const attempt = {
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    duration_ms: Math.round(timing().active_ms * 1.06),
    tool_time_ms: timing().totals.tools,
    tool_calls_truncated: false,
    tool_timing_exact: true,
  };
  return { jobs: [{ job_id: 'source', attempts: [attempt] }] };
}

/** The task's own events, which its Elapsed is counted for (`configure`'s `threadEvents`). */
export const EVENTS = [
  ['tool_use', { id: 'call-1', name: 'Bash', input: { command: 'pytest -q' } }],
  ['tool_result', { tool_use_id: 'call-1', content: '142 passed' }],
  ['message', { text: 'The checkout tests pass.', usage_id: 'm1' }],
].map(([event_type, payload], index) => ({
  id: index + 1,
  seq: index + 1,
  attempt_id: 1,
  job_id: 'source',
  turn_no: 1,
  event_type,
  payload,
  created_at: at(1),
}));

/** Serves the task `source` as this conversation. */
export async function routeContext(page: Page, view: Record<string, unknown> = {}) {
  await page.route('**/api/v1/agent/jobs/trajectory-telemetry', (route) =>
    route.fulfill({ json: telemetry() }),
  );
  await page.route('**/api/v1/agent/jobs/source/thread/**', (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.split('/thread/')[1];
    if (path === 'context') return route.fulfill({ json: contextView(view) });
    if (path === 'context/timing') return route.fulfill({ json: timing() });
    if (path === 'context/dna') {
      const bound = (name: string) => Number(url.searchParams.get(name));
      return route.fulfill({ json: dna(bound('from'), bound('to')) });
    }
    if (path.startsWith('context/requests/')) {
      return route.fulfill({ json: composition(Number(path.split('/').at(-1)) - 1_000) });
    }
    if (path === 'stats') return route.fulfill({ json: stats() });
    if (path.startsWith('context') || path.startsWith('files')) {
      return route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } });
    }
    return route.fallback();
  });
}
