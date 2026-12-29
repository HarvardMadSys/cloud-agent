import { describe, expect, it } from 'vitest';

import type { StoredEvent } from '../trajectory/trajectorySteps';
import { readLatestRequest, type RunRow } from './latestRequest';

// The cases follow the server's (`tests/unit/test_context_profile.py`): the header must name the
// request, size and window the Context tab shows.

type Row = [
  event_type: string,
  payload: Record<string, unknown>,
  attempt_id?: number,
  job_id?: string,
];

function events(...rows: Row[]): StoredEvent[] {
  return rows.map(([event_type, payload, attempt_id = 1, job_id = 'job-a'], index) => ({
    id: index + 1,
    seq: index + 1,
    attempt_id,
    event_type,
    payload,
    created_at: null,
    job_id,
    turn_no: 1,
  }));
}

const claude = (usage_id: string, input: number, read: number, write: number) => ({
  usage_id,
  usage: {
    input_tokens: input,
    cache_read_input_tokens: read,
    cache_creation_input_tokens: write,
    output_tokens: 1,
  },
});

const codex = (inputTokens: number, window: number | null = 258_400) => ({
  protocol: 'codex-app-server',
  notification: {
    method: 'thread/tokenUsage/updated',
    params: {
      threadId: 'main',
      tokenUsage: {
        total: { inputTokens: inputTokens * 2, totalTokens: inputTokens * 2 + 5 },
        last: { inputTokens, cachedInputTokens: 900, outputTokens: 5 },
        modelContextWindow: window,
      },
    },
  },
});

/** The `usage` event the host stores for a Codex call it counted. */
const codexCall = (
  total: number,
  input_tokens: number,
  extra: Record<string, unknown> = { context_window: 258_400 },
) => ({
  input_tokens,
  cache_read_tokens: Math.floor(input_tokens * 0.8),
  cache_write_tokens: 0,
  output_tokens: 5,
  usage_id: `codex:main:${total}`,
  ...extra,
});

/** Codex's own report of a call, naming its turn. */
const codexReport = (total: number, inputTokens: number, turnId: string) => ({
  protocol: 'codex-app-server',
  notification: {
    method: 'thread/tokenUsage/updated',
    params: {
      threadId: 'main',
      turnId,
      tokenUsage: { total: { totalTokens: total }, last: { inputTokens }, modelContextWindow: 9 },
    },
  },
});

const codexTurn = (id: string) => ({
  protocol: 'codex-app-server',
  notification: { method: 'turn/started', params: { turn: { id } } },
});

const codexCompacted = {
  protocol: 'codex-app-server',
  notification: { method: 'thread/compacted', params: {} },
};

const bridge = (event: Record<string, unknown>) => ({ text: JSON.stringify({ event }) });

describe('readLatestRequest', () => {
  it('sums Claude Code’s uncached input, cache reads and cache writes', () => {
    const log = events(
      ['thinking', claude('msg_1', 10, 1000, 200)],
      ['tool_result', {}],
      ['message', claude('msg_2', 5, 1300, 50)],
    );
    expect(readLatestRequest(log)).toEqual({
      tokens: 1355,
      window: null,
      windowFromEarlierRun: false,
      compactedAfter: false,
      tools: null,
    });
  });

  it('takes the window of the agent’s own model once the turn reports it', () => {
    const log = events(
      ['lifecycle', { phase: 'init', model: 'claude-sonnet' }],
      ['message', claude('msg_1', 10, 1000, 200)],
      [
        'lifecycle',
        {
          phase: 'result',
          usage: { input_tokens: 999 },
          usage_scope: 'attempt',
          context_windows: { 'claude-haiku': 100_000, 'claude-sonnet': 200_000 },
        },
      ],
    );
    expect(readLatestRequest(log)).toMatchObject({ tokens: 1210, window: 200_000 });
  });

  it('names no window when several were reported and none is the agent’s model', () => {
    const log = events(
      ['message', claude('msg_1', 10, 0, 0)],
      ['lifecycle', { phase: 'result', context_windows: { a: 100_000, b: 200_000 } }],
    );
    expect(readLatestRequest(log)?.window).toBeNull();
  });

  describe('before the attempt has reported a window', () => {
    const jobs = (...rows: [id: string, runtime: string, model: string][]): RunRow[] =>
      rows.map(([id, runtime, model]) => ({ id, runtime, model }));
    /** A finished run of `model`, and its window. */
    const run = (attempt: number, job: string, model: string | null, window: number): Row[] => [
      ['lifecycle', { phase: 'init', model }, attempt, job],
      ['message', claude(`msg_${attempt}`, 10, 0, 0), attempt, job],
      ['lifecycle', { phase: 'result', context_windows: { w: window } }, attempt, job],
    ];
    const running = (model: string | null): Row[] => [
      ['lifecycle', { phase: 'init', model }, 9, 'job-z'],
      ['message', claude('msg_z', 20, 0, 0), 9, 'job-z'],
    ];
    const read = (rows: Row[], turns: RunRow[]) => readLatestRequest(events(...rows), turns);

    it('takes the one last reported for the same agent and model', () => {
      const turns = jobs(
        ['job-a', 'claude', 'sonnet'],
        ['job-b', 'claude', 'sonnet'],
        ['job-c', 'claude', 'opus'],
        ['job-z', 'claude', 'sonnet'],
      );
      const rows = [
        ...run(1, 'job-a', 'sonnet', 100_000),
        ...run(2, 'job-b', 'sonnet', 200_000),
        ...run(3, 'job-c', 'opus', 1_000_000),
        ...running('sonnet'),
      ];
      expect(read(rows, turns)).toMatchObject({
        tokens: 20,
        window: 200_000,
        windowFromEarlierRun: true,
      });
      const done: Row = [
        'lifecycle',
        { phase: 'result', context_windows: { sonnet: 300_000 } },
        9,
        'job-z',
      ];
      expect(read([...rows, done], turns)).toMatchObject({
        window: 300_000,
        windowFromEarlierRun: false,
      });
    });

    it('takes none across a change of model or agent, or from a run of an unknown model', () => {
      const earlier = run(1, 'job-a', 'opus', 100_000);
      const same = jobs(['job-a', 'claude', 'sonnet'], ['job-z', 'claude', 'sonnet']);
      expect(read([...earlier, ...running('sonnet')], same)?.window).toBeNull();
      const sonnet = run(1, 'job-a', 'sonnet', 100_000);
      const other = jobs(['job-a', 'pi', 'sonnet'], ['job-z', 'claude', 'sonnet']);
      expect(read([...sonnet, ...running('sonnet')], other)?.window).toBeNull();
      const unknown = run(1, 'job-a', null, 100_000);
      const unnamed = jobs(['job-a', 'claude', ''], ['job-z', 'claude', '']);
      expect(read([...unknown, ...running('sonnet')], unnamed)?.window).toBeNull();
      expect(read([...unknown, ...running(null)], unnamed)?.window).toBeNull();
      expect(read([...sonnet, ...running('sonnet')], [])?.window).toBeNull();
    });

    it('uses the turn’s model for an agent that reports none', () => {
      const turns = jobs(['job-a', 'pi', 'kimi'], ['job-z', 'pi', 'kimi']);
      const rows = [...run(1, 'job-a', null, 128_000), ...running(null)];
      expect(read(rows, turns)?.window).toBe(128_000);
    });
  });

  it('does not carry a window over without knowing what the runs used', () => {
    const log = events(
      ['message', claude('msg_1', 10, 0, 0)],
      ['lifecycle', { phase: 'result', context_windows: { a: 100_000 } }],
      ['message', claude('msg_2', 20, 0, 0), 2],
    );
    expect(readLatestRequest(log)).toMatchObject({ tokens: 20, window: null });
  });

  it('leaves out subagents’ requests and a turn’s own total', () => {
    const log = events(
      ['message', claude('main', 10, 0, 0)],
      ['message', { ...claude('sub', 50_000, 0, 0), parent_tool_use_id: 'toolu_1' }],
      ['raw', { ...codex(70_000), agent_thread_id: 'child' }],
      ['usage', { usage_scope: 'attempt', usage: { input_tokens: 90_000 } }],
    );
    expect(readLatestRequest(log)?.tokens).toBe(10);
  });

  it('reads Codex’s input, which holds the cache, with its window', () => {
    expect(readLatestRequest(events(['raw', codex(1000)], ['raw', codex(38_800)]))).toMatchObject({
      tokens: 38_800,
      window: 258_400,
    });
    expect(readLatestRequest(events(['raw', codex(1000, null)]))?.window).toBeNull();
  });

  it('reads a Codex call the host counted, whose input holds the cache, with its window', () => {
    const log = events(['usage', codexCall(1500, 1200)], ['usage', codexCall(40_500, 38_800)]);
    expect(readLatestRequest(log)).toMatchObject({ tokens: 38_800, window: 258_400 });
    // Recorded before the host kept the window.
    expect(readLatestRequest(events(['usage', codexCall(1500, 1200, {})]))).toMatchObject({
      tokens: 1200,
      window: null,
    });
  });

  it('leaves out a Codex subagent’s calls', () => {
    const child = { agent_thread_id: 'sub', usage_id: 'codex:sub:80009' };
    const log = events(['usage', codexCall(1500, 1200)], ['usage', codexCall(0, 80_000, child)]);
    expect(readLatestRequest(log)?.tokens).toBe(1200);
  });

  it('takes a Codex call reported again for the request it repeats', () => {
    const child = { agent_thread_id: 'sub', usage_id: 'codex:sub:80009' };
    const log = events(
      ['usage', codexCall(90_500, 90_000)],
      ['raw', codexCompacted],
      ['usage', codexCall(0, 80_000, child)],
      // As the host once stored Codex's estimate after compacting: before it kept the window.
      ['usage', codexCall(90_500, 0, {})],
    );
    expect(readLatestRequest(log)).toMatchObject({ tokens: 90_000, compactedAfter: true });
  });

  it('says that a Codex call without counts has no known size', () => {
    // It leaves the thread's total as it was, unlike a call with counts.
    const counted: Row[] = [
      ['usage', codexCall(1500, 1200)],
      ['usage', codexCall(1500, 0)],
    ];
    const reported: Row[] = [
      ['raw', codexReport(1500, 1200, 't1')],
      ['raw', codexReport(1500, 0, 't1')],
    ];
    for (const [call, uncounted] of [counted, reported]) {
      const log = events(call, uncounted, uncounted);
      expect(readLatestRequest(log)).toMatchObject({ tokens: null });
    }
  });

  it('takes a Codex call replayed on resume for the earlier run’s', () => {
    const before: Row[] = [
      ['raw', codexTurn('t1')],
      ['usage', codexCall(90_500, 90_000)],
      ['raw', codexCompacted],
    ];
    const resumed: Row[] = [
      ['raw', codexReport(90_500, 90_000, 't1'), 2],
      ['raw', codexTurn('t2'), 2],
    ];
    const earlier = { tokens: 90_000, window: 258_400, compactedAfter: true };
    expect(readLatestRequest(events(...before, ...resumed))).toMatchObject(earlier);
    // Codex restates it under the new turn when it compacts first, and the host counts that.
    const restated: Row = ['usage', codexCall(90_500, 90_000), 2];
    expect(readLatestRequest(events(...before, ...resumed, restated))).toMatchObject(earlier);
    const own: Row = ['usage', codexCall(98_600, 8_000), 2];
    expect(readLatestRequest(events(...before, ...resumed, own))).toMatchObject({
      tokens: 8_000,
      compactedAfter: false,
    });
    // Before the host counted calls, each one was stored as Codex reported it.
    const report: Row = ['raw', codexReport(98_600, 8_000, 't2'), 2];
    expect(readLatestRequest(events(...before, ...resumed, report))?.tokens).toBe(8_000);
  });

  it('takes Codex’s repeated totals for the request they repeat', () => {
    const log = events(['raw', codex(90_000)], ['raw', codexCompacted], ['raw', codex(90_000)]);
    expect(readLatestRequest(log)).toMatchObject({ tokens: 90_000, compactedAfter: true });
    const next = events(['raw', codex(90_000)], ['raw', codexCompacted], ['raw', codex(8_000)]);
    expect(readLatestRequest(next)).toMatchObject({ tokens: 8_000, compactedAfter: false });
  });

  it('keeps the request before a record that is no request', () => {
    const none = { inputTokens: 0, cachedInputTokens: 0, outputTokens: 0, totalTokens: 0 };
    const usage = (last: object, total: object): Row => {
      const tokenUsage = { last, total, modelContextWindow: 258_400 };
      const params = { threadId: 'main', tokenUsage };
      const notification = { method: 'thread/tokenUsage/updated', params };
      return ['raw', { protocol: 'codex-app-server', notification }];
    };
    const thread = { ...none, inputTokens: 2400, outputTokens: 10, totalTokens: 2410 };
    // Codex's own estimate after compacting, and when a request exceeded the window.
    const compacted = usage({ ...none, totalTokens: 9000 }, thread);
    const full = usage(none, { ...none, totalTokens: 258_400 });
    for (const estimate of [compacted, full]) {
      expect(readLatestRequest(events(['raw', codex(1200)], estimate))?.tokens).toBe(1200);
      expect(readLatestRequest(events(estimate))).toBeNull();
    }
    // A request whose endpoint reported no counts has no total either.
    expect(readLatestRequest(events(['raw', codex(1200)], usage(none, thread)))).toMatchObject({
      tokens: null,
    });
    // A message Claude Code wrote itself, such as an API error, is stored without usage.
    const own: Row = ['message', { text: 'Prompt is too long', usage: null, usage_id: 'own' }];
    const answered: Row = ['message', claude('msg_1', 10, 1000, 200)];
    expect(readLatestRequest(events(answered, own))?.tokens).toBe(1210);
  });

  it('reads pi’s usage event and the window of its snapshot', () => {
    const log = events(
      [
        'lifecycle',
        { phase: 'context_snapshot', snapshot: { status: 'ok', context_window: 128_000 } },
      ],
      ['usage', { input_tokens: 100, cache_read_tokens: 20, cache_write_tokens: 3 }],
    );
    expect(readLatestRequest(log)).toMatchObject({ tokens: 123, window: 128_000 });
  });

  it('reads the finished step in an OpenCode raw line, which has no window', () => {
    const part = {
      id: 'part_1',
      type: 'step-finish',
      tokens: { input: 100, output: 9, cache: { read: 2000, write: 0 } },
    };
    const log = events(
      ['raw', bridge({ type: 'message.part.updated', properties: { part } })],
      ['raw', { text: 'a clipped line with step-finish in it {' }],
    );
    expect(readLatestRequest(log)).toMatchObject({ tokens: 2100, window: null });
  });

  it('says when the agent compacted the conversation after the request', () => {
    const request: Row = ['message', claude('msg_1', 10, 90_000, 0)];
    const after = (row: Row) => readLatestRequest(events(request, row))?.compactedAfter;
    expect(after(['lifecycle', { phase: 'compact_boundary' }])).toBe(true);
    expect(after(['lifecycle', { phase: 'compact_boundary', completed: false }])).toBe(false);
    expect(after(['raw', bridge({ type: 'session.compacted' })])).toBe(true);
    const params = { item: { type: 'contextCompaction' } };
    expect(
      after([
        'raw',
        { protocol: 'codex-app-server', notification: { method: 'item/completed', params } },
      ]),
    ).toBe(true);
    const next = events(
      request,
      ['lifecycle', { phase: 'compact_boundary' }],
      ['message', claude('msg_2', 10, 9_000, 0)],
    );
    expect(readLatestRequest(next)).toMatchObject({ tokens: 9010, compactedAfter: false });
  });

  it('sizes the tool schemas the request’s own attempt sent, as the server estimates them', () => {
    const prefix = (tools: Record<string, number>) => ({
      phase: 'request_prefix',
      prefix: { fp: 'a', system: { chars: 40, ascii: 40, cjk: 0 }, tools },
    });
    const log = events(
      ['lifecycle', prefix({ count: 0, chars: 0, ascii: 0, cjk: 0 })],
      ['lifecycle', prefix({ count: 34, chars: 112, ascii: 101, cjk: 6 })],
      ['lifecycle', prefix({ count: 3, chars: 9000, ascii: 9000, cjk: 0 })],
      ['message', claude('msg_1', 10, 0, 0)],
    );
    // ceil(101 / 4) + 6 + ceil(5 / 2)
    expect(readLatestRequest(log)?.tools).toEqual({ count: 34, tokens: 35 });
  });

  describe('when the endpoint counts no input as the answer begins', () => {
    const before: Row = ['message', claude('msg_1', 10, 1000, 200)];
    const unsized: Row = ['thinking', claude('msg_2', 0, 0, 0)];
    const outputOnly: Row = ['usage', { usage_id: 'msg_2', usage: { output_tokens: 7 } }];

    it('takes the size that the end of the answer reports', () => {
      const sized: Row = ['usage', claude('msg_2', 100, 48_000, 0)];
      expect(readLatestRequest(events(before, unsized, sized))?.tokens).toBe(48_100);
      // Answered wholly from the cache: it has a size all the same.
      const cached: Row = ['usage', claude('msg_2', 0, 48_000, 0)];
      expect(readLatestRequest(events(before, unsized, cached))?.tokens).toBe(48_000);
    });

    it('says that the size is unknown when nothing reports it, and never 0', () => {
      const window: Row = ['lifecycle', { phase: 'result', context_windows: { m: 200_000 } }];
      expect(readLatestRequest(events(before, unsized, outputOnly, window))).toMatchObject({
        tokens: null,
        window: 200_000,
      });
      const pi: Row = ['usage', { input_tokens: 0, cache_read_tokens: 0 }];
      const step = bridge({
        type: 'message.part.updated',
        properties: { part: { type: 'step-finish', tokens: { input: 0, output: 7 } } },
      });
      for (const row of [['raw', codex(0)], ['raw', step], pi] as Row[]) {
        expect(readLatestRequest(events(before, row))).toMatchObject({ tokens: null });
      }
    });

    it('takes no size for a request whose blocks are not held, as on the server', () => {
      const late: Row = ['usage', claude('msg_2', 100, 48_000, 0)];
      const delegated: Row = ['message', { ...unsized[1], parent_tool_use_id: 'toolu_1' }];
      const otherAttempt: Row = ['message', unsized[1], 2];
      for (const rows of [[], [delegated], [otherAttempt]] as Row[][]) {
        expect(readLatestRequest(events(...rows, before, late))?.tokens).toBe(1210);
      }
      expect(readLatestRequest(events(late))).toBeNull();
      // The size it began with stays.
      const sized: Row = ['message', claude('msg_2', 5, 1300, 50)];
      expect(readLatestRequest(events(before, sized, late))?.tokens).toBe(1355);
    });

    it('keeps the request before it while the answer still streams', () => {
      const own: Row[] = [
        unsized,
        ['raw', { preview_id: 'msg_2:1', delta: 'I am' }],
        ['model_request', { outcome: 'completed', model: 'claude-haiku' }],
        ['stage', { ended: 'startup' }],
        ['thinking', { ...claude('msg_9', 5, 5, 5), parent_tool_use_id: 'toolu_1' }],
        ['message', claude('msg_2', 0, 0, 0)],
      ];
      expect(readLatestRequest(events(before, ...own))?.tokens).toBe(1210);
      expect(readLatestRequest(events(...own))).toBeNull();
      for (const end of [outputOnly, ['tool_result', {}], ['lifecycle', {}]] as Row[]) {
        expect(readLatestRequest(events(before, ...own, end))).toMatchObject({ tokens: null });
      }
    });
  });

  it('is null when no event reports a request', () => {
    expect(readLatestRequest([])).toBeNull();
    expect(
      readLatestRequest(events(['lifecycle', { phase: 'started' }], ['message', { text: 'Hi' }])),
    ).toBeNull();
  });
});
