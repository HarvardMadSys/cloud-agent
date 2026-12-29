import { describe, expect, it } from 'vitest';

import type { AttemptLog } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { attemptLog, happened, text, told } from '@/test/trajectories';
import { readLatestRequest, type RunRow } from './latestRequest';

// The header must name the request, size and window that the Context tab shows, which the server
// reads (`tests/unit/test_context_profile.py`).

type Told = ReturnType<typeof told>;

/** An answer to a request of `prompt_tokens`, or to one that said no size. */
const answer = (prompt_tokens?: number, fields: Partial<Told> = {}) =>
  told('answer', { ...fields, facts: { prompt_tokens, ...fields.facts } });
const ended = (context_windows: Record<string, number>) => happened('result', { context_windows });
const init = (model: string | null) => happened('init', { model });

const readLogs = (logs: AttemptLog[], jobs?: RunRow[]) =>
  readLatestRequest(withRead(NO_TRAJECTORY, logs), jobs);
/** The latest request of a conversation of one attempt. */
const read = (...spans: Told[]) => readLogs([attemptLog(spans)]);

describe('the latest request', () => {
  it('is the last answer of the agent that said how large its input was', () => {
    expect(read(answer(1210), text('Hi'), answer(1355), answer())).toEqual({
      tokens: 1355,
      window: null,
      windowFromEarlierRun: false,
      compactedAfter: false,
      tools: null,
    });
  });

  it('is not one of a subagent', () => {
    expect(read(answer(10), answer(50_000, { agent: 1 }))?.tokens).toBe(10);
  });

  it('is of the newest attempt that has one, whatever its turn', () => {
    const logs = [
      attemptLog([answer(300)], { attempt_id: 3, job_id: 'job-b' }),
      attemptLog([answer(100)], { attempt_id: 1, job_id: 'job-a' }),
      attemptLog([text('Hi')], { attempt_id: 4, job_id: 'job-b' }),
      attemptLog([answer(200)], { attempt_id: 2, job_id: 'job-a' }),
    ];
    expect(readLogs(logs)?.tokens).toBe(300);
  });

  it('is not known while the records of a later attempt are missing', () => {
    const earlier = attemptLog([answer(100)], { attempt_id: 1, whole: true });
    const missing = attemptLog([], { attempt_id: 2, whole: false });
    expect(readLogs([earlier, missing])).toBeNull();
    expect(
      readLogs([
        { ...missing, attempt_id: 1 },
        { ...earlier, attempt_id: 2 },
      ])?.tokens,
    ).toBe(100);
  });

  it('is null while none is recorded', () => {
    expect(readLatestRequest(NO_TRAJECTORY)).toBeNull();
    expect(read(happened('started'), text('Hi'))).toBeNull();
  });

  it('has no known size where its endpoint counted no input, and never 0', () => {
    expect(read(answer(1210), answer(0))).toMatchObject({ tokens: null });
  });

  it('is the one before while an answer without a size is still being written', () => {
    const spans = [answer(1210), answer(0, { state: 'open' })];
    expect(readLogs([attemptLog(spans, { status: 'running' })])?.tokens).toBe(1210);
    expect(readLogs([attemptLog(spans.slice(1), { status: 'running' })])).toBeNull();
    // One that says its size as it begins is not waited for.
    const sized = [answer(1210), answer(1355, { state: 'open' })];
    expect(readLogs([attemptLog(sized, { status: 'running' })])?.tokens).toBe(1355);
    // The attempt ended before the answer did.
    expect(read(...spans)).toMatchObject({ tokens: null });
  });
});

describe('the window of the latest request', () => {
  it('is the one its answer names (Codex)', () => {
    const codex = answer(38_800, { facts: { context_window: 258_400 } });
    expect(read(answer(1200), codex)).toMatchObject({ tokens: 38_800, window: 258_400 });
  });

  it('is that of the agent’s own model once its attempt reports it', () => {
    const windows = { 'claude-haiku': 100_000, 'claude-sonnet': 200_000 };
    expect(read(init('claude-sonnet'), answer(1210), ended(windows))?.window).toBe(200_000);
  });

  it('is not named when several were reported and none is of the agent’s model', () => {
    expect(read(answer(10), ended({ a: 100_000, b: 200_000 }))?.window).toBeNull();
  });

  it('is that of the runtime’s snapshot (pi)', () => {
    const snapshot = { status: 'ok', context_window: 128_000 };
    expect(read(happened('context_snapshot', { snapshot }), answer(123))?.window).toBe(128_000);
  });

  describe('before the attempt has reported one', () => {
    const jobs = (...rows: [id: string, runtime: string, model: string][]): RunRow[] =>
      rows.map(([id, runtime, model]) => ({ id, runtime, model }));
    /** A finished run of `model`, and its window. */
    const run = (attempt_id: number, job_id: string, model: string | null, window: number) =>
      attemptLog([init(model), answer(10), ended({ w: window })], { attempt_id, job_id });
    const running = (model: string | null, ...more: Told[]) =>
      attemptLog([init(model), answer(20), ...more], { attempt_id: 9, job_id: 'job-z' });

    it('is the one last reported for the same agent and model', () => {
      const turns = jobs(
        ['job-a', 'claude', 'sonnet'],
        ['job-b', 'claude', 'sonnet'],
        ['job-c', 'claude', 'opus'],
        ['job-z', 'claude', 'sonnet'],
      );
      const earlier = [
        run(1, 'job-a', 'sonnet', 100_000),
        run(2, 'job-b', 'sonnet', 200_000),
        run(3, 'job-c', 'opus', 1_000_000),
      ];
      expect(readLogs([...earlier, running('sonnet')], turns)).toMatchObject({
        tokens: 20,
        window: 200_000,
        windowFromEarlierRun: true,
      });
      const done = running('sonnet', ended({ sonnet: 300_000 }));
      expect(readLogs([...earlier, done], turns)).toMatchObject({
        window: 300_000,
        windowFromEarlierRun: false,
      });
    });

    it('is none across a change of model or agent, or from a run of an unknown model', () => {
      const windowOf = (earlier: AttemptLog, model: string | null, turns: RunRow[]) =>
        readLogs([earlier, running(model)], turns)?.window;
      const opus = run(1, 'job-a', 'opus', 100_000);
      const same = jobs(['job-a', 'claude', 'sonnet'], ['job-z', 'claude', 'sonnet']);
      expect(windowOf(opus, 'sonnet', same)).toBeNull();
      const sonnet = run(1, 'job-a', 'sonnet', 100_000);
      const other = jobs(['job-a', 'pi', 'sonnet'], ['job-z', 'claude', 'sonnet']);
      expect(windowOf(sonnet, 'sonnet', other)).toBeNull();
      const unknown = run(1, 'job-a', null, 100_000);
      const unnamed = jobs(['job-a', 'claude', ''], ['job-z', 'claude', '']);
      expect(windowOf(unknown, 'sonnet', unnamed)).toBeNull();
      expect(windowOf(unknown, null, unnamed)).toBeNull();
      expect(windowOf(sonnet, 'sonnet', [])).toBeNull();
    });

    it('goes by the turn’s model for an agent that reports none', () => {
      const turns = jobs(['job-a', 'pi', 'kimi'], ['job-z', 'pi', 'kimi']);
      expect(readLogs([run(1, 'job-a', null, 128_000), running(null)], turns)?.window).toBe(
        128_000,
      );
    });
  });
});

describe('a compaction after the latest request', () => {
  const at = (second: number) => `2026-12-22T10:00:${String(second).padStart(2, '0')}.000Z`;
  const compaction = (fields: Partial<Told> = {}) => happened('compaction_start', {}, fields);

  it('is one that was done after it', () => {
    expect(read(answer(90_000), compaction())?.compactedAfter).toBe(true);
    expect(read(answer(90_000), happened('compact_boundary'))?.compactedAfter).toBe(true);
    expect(read(answer(90_000), happened('thread/compacted'))?.compactedAfter).toBe(true);
    expect(read(answer(90_000), compaction(), answer(9_000))?.compactedAfter).toBe(false);
  });

  it('is not one that goes on, was given up, came to nothing or was a subagent’s', () => {
    for (const none of [
      compaction({ state: 'open' }),
      compaction({ state: 'stopped' }),
      compaction({ data: { completed: false } }),
      compaction({ agent: 1 }),
    ]) {
      expect(read(answer(90_000), none)?.compactedAfter).toBe(false);
    }
  });

  it('can have begun before it, as the request that writes the summary is part of it', () => {
    const began = compaction({ started_at: at(1), duration_ms: 5_000 });
    expect(read(began, answer(90_000, { started_at: at(2) }))?.compactedAfter).toBe(true);
    expect(read(began, answer(9_000, { started_at: at(7) }))?.compactedAfter).toBe(false);
  });

  it('can be the first thing of a later attempt', () => {
    const logs = [
      attemptLog([answer(90_000)], { attempt_id: 1 }),
      attemptLog([compaction()], { attempt_id: 2, attempt_no: 2 }),
    ];
    expect(readLogs(logs)).toMatchObject({ tokens: 90_000, compactedAfter: true });
  });
});

describe('the tools of the latest request', () => {
  it('are sized from the first prefix that offers any, as the server estimates them', () => {
    const prefix = (tools: Record<string, number>) =>
      happened('request_prefix', { prefix: { fp: 'a', tools } });
    const latest = read(
      prefix({ count: 0, chars: 0, ascii: 0, cjk: 0 }),
      prefix({ count: 34, chars: 112, ascii: 101, cjk: 6 }),
      prefix({ count: 3, chars: 9000, ascii: 9000, cjk: 0 }),
      answer(10),
    );
    // ceil(101 / 4) + 6 + ceil(5 / 2)
    expect(latest?.tools).toEqual({ count: 34, tokens: 35 });
  });
});
