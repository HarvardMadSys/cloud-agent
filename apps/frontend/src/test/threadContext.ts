// A conversation's context as the server sends it. A test names what it is about.

import type {
  CompositionCategoryApi,
  CompositionEntryApi,
  ContextEventApi,
  ContextPointApi,
  ReconstructedCompositionApi,
  RequestCompositionApi,
  ThreadContextApi,
  ThreadTimingApi,
} from '@/lib/api/agents';

/** A request that the provider counted no tokens of. The run's number is also its attempt's. */
export function contextPoint(
  index: number,
  fields: Partial<ContextPointApi> = {},
): ContextPointApi {
  const { turn_no = 1 } = fields;
  return {
    index,
    job_id: `j${turn_no}`,
    turn_no,
    span_id: `${turn_no}:${index + 1}`,
    at: null,
    prompt_tokens: null,
    cache_read_tokens: null,
    cache_write_tokens: null,
    uncached_input_tokens: null,
    output_tokens: null,
    context_window: null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
    categories: [],
    step_ms: null,
    ...fields,
  };
}

/** The platform's memories, of no known size. */
export function contextEvent(fields: Partial<ContextEventApi> = {}): ContextEventApi {
  const { turn_no = 1 } = fields;
  return {
    kind: 'injection',
    source: 'platform_memory',
    label: null,
    names: [],
    items: null,
    job_id: `j${turn_no}`,
    turn_no,
    span_id: `${turn_no}:1`,
    at: null,
    chars: null,
    tokens: null,
    before_tokens: null,
    after_tokens: null,
    observed_before: null,
    observed_after: null,
    next_request: null,
    from_value: null,
    to_value: null,
    superseded: false,
    copied: false,
    ...fields,
  };
}

/** A finished conversation: what the test leaves out follows from its requests and events. */
export function threadContext(fields: Partial<ThreadContextApi> = {}): ThreadContextApi {
  const { requests = [], events = [] } = fields;
  const point = requests.at(-1);
  const count = (kind: ContextEventApi['kind']) =>
    events.filter((event) => event.kind === kind && !event.superseded).length;
  return {
    thread_id: 't1',
    generated_at: '2026-10-29T12:00:00Z',
    latest: point ? { point, compacted_after: false, turn_active: false } : null,
    peak: requests.reduce<ContextPointApi | null>(
      (most, one) => ((one.prompt_tokens ?? 0) > (most?.prompt_tokens ?? 0) ? one : most),
      null,
    ),
    turns: [...new Map(requests.map((one) => [one.job_id, one])).values()].map(
      ({ job_id, turn_no }) => ({
        job_id,
        turn_no,
        state: 'succeeded',
        requests: requests.filter((one) => one.job_id === job_id).length,
      }),
    ),
    category_keys: [],
    requests,
    main_requests: requests.length,
    subagent_requests: 0,
    recorded: { shares: [], total_tokens: 0, not_recorded: [], turns: 0, truncated: false },
    events,
    event_counts: {
      injection: count('injection'),
      compaction: count('compaction'),
      prune: count('prune'),
      model_switch: count('model_switch'),
      mode: count('mode'),
    },
    events_omitted: 0,
    event_capabilities: [],
    ...fields,
  };
}

/** What a tool of the first run printed. */
export function compositionEntry(fields: Partial<CompositionEntryApi> = {}): CompositionEntryApi {
  const { turn_no = 1, tokens = 1 } = fields;
  return {
    category: 'tool_results',
    name: 'Bash',
    span_id: `${turn_no}:1`,
    side: 'output',
    job_id: `j${turn_no}`,
    turn_no,
    position: 0,
    chars: tokens * 4,
    tokens,
    truncated: false,
    preview: '',
    ...fields,
  };
}

/** The message that started a run. It is no span's text. */
export function promptEntry(fields: Partial<CompositionEntryApi> = {}): CompositionEntryApi {
  return compositionEntry({ category: 'user', name: null, span_id: null, side: null, ...fields });
}

/** A category that `entries` texts add up to. */
export function compositionCategory(
  key: CompositionCategoryApi['key'],
  tokens: number,
  entries = 1,
): CompositionCategoryApi {
  return { key, entries, chars: tokens * 4, tokens, truncated_entries: 0 };
}

/** What `request` carried, from an agent whose own account was not read. */
export function requestComposition(
  request: ContextPointApi,
  entries: CompositionEntryApi[] = [],
  {
    reconstructed,
    ...fields
  }: Partial<Omit<RequestCompositionApi, 'reconstructed'>> & {
    reconstructed?: Partial<ReconstructedCompositionApi>;
  } = {},
): RequestCompositionApi {
  return {
    request,
    runtime: 'claude-code',
    native: null,
    native_relation: null,
    native_status: 'not_collected',
    prefix: null,
    platform: [],
    reconstructed: {
      categories: [...new Set(entries.map(({ category }) => category))].map((key) => {
        const own = entries.filter(({ category }) => category === key);
        const sum = (pick: (entry: CompositionEntryApi) => number) =>
          own.reduce((total, entry) => total + pick(entry), 0);
        return {
          key,
          entries: own.length,
          chars: sum(({ chars }) => chars),
          tokens: sum(({ tokens }) => tokens),
          truncated_entries: sum(({ truncated }) => Number(truncated)),
        };
      }),
      entries,
      entries_omitted: 0,
      boundary: null,
      excluded: {},
      copied_turns: 0,
      capped: false,
      ...reconstructed,
    },
    ...fields,
  };
}

/** One run whose steps have times that nothing splits. */
export function threadTiming(fields: Partial<ThreadTimingApi> = {}): ThreadTimingApi {
  return {
    active_ms: 1000,
    totals: { reasoning: 0, text: 0, toolarg: 0, tools: 400, unsplit: 600 },
    executions: 1,
    tool_calls: 1,
    untimed_tool_calls: 0,
    blocks: {},
    segments: [],
    segments_merged: false,
    ...fields,
  };
}
