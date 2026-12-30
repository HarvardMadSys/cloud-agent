// A long conversation's Context data: several runs, a compaction part way, and a measured prefix.
import type { Page } from '@playwright/test';
import type {
  CompositionEntryApi,
  ContextPointApi,
  DnaBandsApi,
  ThreadContextApi,
  TimingKind,
} from '../src/lib/api/agents/context';
import {
  compositionEntry,
  contextEvent,
  contextPoint,
  requestComposition,
  threadContext,
  threadTiming,
} from '../src/test/threadContext';
import { answer, attempt, call, text } from './turns';

export const WINDOW = 200_000;
const KEYS: ThreadContextApi['category_keys'] = [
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
  const made: (ContextPointApi & { prompt_tokens: number })[] = [];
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
      const point = contextPoint(index, {
        job_id: 'source',
        turn_no: run + 1,
        at: at(index),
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
      });
      made.push({ ...point, prompt_tokens: prompt });
      before = prompt;
      index += 1;
    }
  }
  return made;
}

export const REQUESTS = requests();

export function contextView(overrides: Partial<ThreadContextApi> = {}) {
  const compaction = REQUESTS[COMPACTED];
  const before = REQUESTS[COMPACTED - 1];
  const shares = KEYS.map((key, k) => ({
    key,
    tokens: before.categories[k] + REQUESTS[REQUESTS.length - 1].categories[k],
    items: 12 + k * 9,
  }));
  return threadContext({
    thread_id: 'thread-source',
    generated_at: at(REQUESTS.length + 3),
    turns: RUNS.map((requests, run) => ({
      job_id: 'source',
      turn_no: run + 1,
      state: 'succeeded',
      requests,
    })),
    requests: REQUESTS,
    subagent_requests: 7,
    category_keys: KEYS,
    recorded: {
      shares,
      total_tokens: shares.reduce((sum, one) => sum + one.tokens, 0),
      not_recorded: [],
      turns: RUNS.length,
      truncated: false,
    },
    events: [
      contextEvent({
        label: 'Project memories',
        names: ['conventions', 'deploy-notes'],
        items: 2,
        job_id: 'source',
        at: at(0),
        chars: 7_200,
        tokens: 1_800,
        next_request: 0,
      }),
      contextEvent({
        kind: 'compaction',
        source: 'cli_compact_boundary',
        label: 'auto',
        job_id: 'source',
        turn_no: compaction.turn_no,
        span_id: `${compaction.turn_no}:900`,
        at: compaction.at,
        before_tokens: before.prompt_tokens,
        after_tokens: compaction.prompt_tokens,
        observed_before: before.prompt_tokens,
        observed_after: compaction.prompt_tokens,
        next_request: COMPACTED,
      }),
    ],
    ...overrides,
  });
}

const NAMES: Record<CompositionEntryApi['category'], (string | null)[]> = {
  user: [null],
  inject: ['Project memories', 'Attached files'],
  skill: ['test-runner', 'release-notes'],
  summary: [null],
  assistant: [null],
  reasoning: [null],
  tool_calls: ['Bash', 'Read', 'Edit', 'Grep'],
  tool_results: [
    'Bash: pytest -q',
    'Read: app/checkout.py',
    'Grep: apply_discounts',
    'Read: app/pricing.py',
  ],
};
/** What the model read is the input of its span, and what it wrote the output. */
const READ: readonly CompositionEntryApi['category'][] = ['user', 'inject', 'skill', 'tool_calls'];

export function composition(index: number) {
  const request = REQUESTS[index];
  const first = index >= COMPACTED ? COMPACTED : 0;
  const entries: CompositionEntryApi[] = [];
  for (const [k, category] of KEYS.entries()) {
    let left = request.categories[k];
    for (let i = first; i <= index && left > 0; i += 1) {
      const { turn_no, categories } = REQUESTS[i];
      const grown = categories[k] - (i > first ? REQUESTS[i - 1].categories[k] : 0);
      if (grown <= 0) continue;
      const names = NAMES[category];
      entries.push(
        compositionEntry({
          category,
          name: names[i % names.length],
          span_id: `${turn_no}:${100 + i * 10 + k}`,
          side: READ.includes(category) ? 'input' : 'output',
          job_id: 'source',
          turn_no,
          position: i * 10 + k,
          tokens: Math.min(grown, left),
          truncated: grown > 9_000,
          preview:
            'FAILED tests/test_checkout.py::test_empty_cart - ZeroDivisionError: division by zero',
        }),
      );
      left -= grown;
    }
  }
  // By size, as the server lists them.
  entries.sort((a, b) => b.tokens - a.tokens);
  return requestComposition(request, entries, {
    prefix: {
      system_chars: SYSTEM * 4,
      system_tokens: SYSTEM,
      system_parts: 3,
      tool_count: 24,
      tool_tokens: TOOLS,
      tools: ['Bash', 'mcp__github__create_pull_request', 'Edit', 'Read', 'Grep', 'WebFetch'].map(
        (label, i) => ({ label, chars: 10_400 - i * 1_360, tokens: 2_600 - i * 340 }),
      ),
      tools_omitted: 18,
      other_prefixes: 2,
    },
    reconstructed: { boundary: index >= COMPACTED ? { turn_no: 4 } : null },
  });
}

const TIMING_KINDS: TimingKind[] = ['reasoning', 'toolarg', 'tools', 'text', 'unsplit'];

export function timing() {
  const segments: { kind: TimingKind; start_ms: number; end_ms: number }[] = [];
  const totals: Record<TimingKind, number> = {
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
  return threadTiming({
    active_ms: start,
    totals,
    executions: RUNS.length,
    tool_calls: 57,
    blocks: { reasoning: 30, text: 30, toolarg: 30 },
    segments,
  });
}

export function stats() {
  const sum = (pick: (one: ContextPointApi) => number | null) =>
    REQUESTS.reduce((total, one) => total + (pick(one) ?? 0), 0);
  const read = sum((one) => one.cache_read_tokens);
  const write = sum((one) => one.cache_write_tokens);
  const uncached = sum((one) => one.uncached_input_tokens);
  return {
    turns: RUNS.length,
    input_tokens: uncached,
    output_tokens: sum((one) => one.output_tokens),
    cache_read_tokens: read,
    cache_write_tokens: write,
    uncached_input_tokens: uncached,
    cache_hit_ratio: read / (read + write + uncached),
    output_tokens_per_second: 71.6,
  };
}

/** Each recorded item of a request, in order: the DNA view's bands. */
function dna(from: number, to: number): DnaBandsApi {
  return {
    requests: REQUESTS.slice(from, to + 1).map(({ index, span_id }) => ({
      index,
      span_id,
      items: composition(index).reconstructed.entries.map((entry) => [
        `${entry.span_id}:${entry.side}`,
        entry.category,
        entry.tokens,
      ]),
      folded_tokens: 0,
    })),
    texts_capped: false,
  };
}

/** What the conversation did, with the length that its Elapsed is counted from. */
export const ATTEMPT = attempt(
  [
    answer(
      {
        response_id: 'm1',
        prompt_tokens: REQUESTS.at(-1)!.prompt_tokens!,
        context_window: WINDOW,
      },
      { started_at: at(1) },
    ),
    call('Bash', { command: 'pytest -q' }, '142 passed', { started_at: at(1), duration_ms: 0 }),
    text('The checkout tests pass.', { started_at: at(1) }),
  ],
  {
    duration_ms: Math.round(timing().active_ms * 1.06),
    tool_time_ms: timing().totals.tools,
    tool_timing_exact: true,
  },
);

/** Serves the task `source` as this conversation. */
export async function routeContext(page: Page, view: Partial<ThreadContextApi> = {}) {
  await page.route('**/api/v1/tasks/source/**', (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.split('/tasks/source/')[1];
    if (path === 'context') return route.fulfill({ json: contextView(view) });
    if (path === 'context/timing') return route.fulfill({ json: timing() });
    if (path === 'context/dna') {
      const bound = (name: string) => Number(url.searchParams.get(name));
      return route.fulfill({ json: dna(bound('from'), bound('to')) });
    }
    if (path.startsWith('context/requests/')) {
      const spanId = decodeURIComponent(path.split('/').at(-1)!);
      const { index } = REQUESTS.find((one) => one.span_id === spanId)!;
      return route.fulfill({ json: composition(index) });
    }
    if (path === 'stats') return route.fulfill({ json: stats() });
    if (path.startsWith('context') || path.startsWith('file-activity')) {
      return route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } });
    }
    return route.fallback();
  });
}
