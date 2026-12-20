// The run's own status as Chat reads it from the log: a model provider's
// refusals and the CLI's retries, and the diagnostics only the Detailed view
// lists. The events are shaped as the host records them.

import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayEvent } from './events';
import { displayEvents, TranscriptFold } from './transcriptFold';

function event(
  id: number,
  event_type: string,
  payload: Record<string, unknown> = {},
  created_at: string | null = null,
  attempt_id = 1,
): AgentJobEventApi {
  return { id, attempt_id, seq: id, event_type, payload, created_at };
}

/** Claude Code's `api_retry` notice, as the host's adapter records it. */
function retry(id: number, attempt: number, delay: number, at: string): AgentJobEventApi {
  return event(
    id,
    'lifecycle',
    {
      phase: 'api_retry',
      attempt,
      max_retries: 15,
      retry_delay_ms: delay,
      error_status: 529,
    },
    at,
  );
}

describe('a model provider being retried', () => {
  it('keeps every notice with its reported delay and attempt', () => {
    for (const [attempt, delay] of [
      [1, 5000],
      [2, 10000],
    ]) {
      const payload = { error_status: 503, attempt, max_retries: 10, retry_delay_ms: delay };
      expect(
        toDisplayEvent(event(attempt, 'lifecycle', { phase: 'api_retry', ...payload })),
      ).toEqual({
        kind: 'model_retry',
        attempt,
        maxRetries: 10,
        delayMs: delay,
        unavailable: true,
        sourceEventId: attempt,
      });
    }
  });

  it.each([
    [
      { retry_delay_ms: 0, attempt: 1 },
      { attempt: 1, delayMs: 0 },
    ],
    [{ retry_delay_ms: 4500 }, { delayMs: 4500 }],
    [{ retry_delay_ms: -1, attempt: '2', max_retries: Number.NaN }, {}],
  ])('does not invent missing retry timing or counts: %j', (payload, kept) => {
    expect(toDisplayEvent(event(1, 'lifecycle', { phase: 'api_retry', ...payload }))).toEqual({
      kind: 'model_retry',
      ...kept,
      sourceEventId: 1,
    });
  });

  it('folds back-to-back retries into one row with the latest numbers and the first id', () => {
    const log = [
      event(1, 'lifecycle', { phase: 'init' }),
      ...[1, 2, 3, 4, 5, 6].map((attempt) =>
        retry(1 + attempt, attempt, 1000 * 2 ** attempt, `2026-12-19T10:00:0${attempt}Z`),
      ),
      event(8, 'message', { text: 'Done.' }),
    ];

    const rows = displayEvents(log, RUNNING_JOB);

    expect(rows.map((row) => row.kind)).toEqual(['lifecycle', 'model_retry', 'message']);
    expect(rows[1]).toEqual({
      kind: 'model_retry',
      attempt: 6,
      maxRetries: 15,
      delayMs: 64000,
      notices: 6,
      at: '2026-12-19T10:00:06Z',
      attemptNo: 1,
      sourceEventId: 2,
    });
  });

  it('gives each request its own row, and each attempt of the turn', () => {
    const rows = displayEvents(
      [
        retry(1, 1, 1000, '2026-12-19T10:00:01Z'),
        event(2, 'tool_use', { id: 'call', name: 'Bash', input: { command: 'ls' } }),
        retry(3, 1, 1000, '2026-12-19T10:00:03Z'),
        { ...retry(4, 1, 1000, '2026-12-19T10:00:04Z'), attempt_id: 2 },
      ],
      RUNNING_JOB,
    );

    expect(rows.map((row) => [row.kind, row.sourceEventId, row.attemptNo])).toEqual([
      ['model_retry', 1, 1],
      ['tool_use', 2, 1],
      ['model_retry', 3, 1],
      ['model_retry', 4, 2],
    ]);
  });

  it('keeps the row where it is while notices stream in, as a reload reads it', () => {
    const log = [1, 2, 3].map((attempt) =>
      retry(attempt, attempt, 2000, `2026-12-19T10:00:0${attempt}Z`),
    );
    const fold = new TranscriptFold(RUNNING_JOB);
    for (const notice of log) {
      expect(fold.append([notice])).not.toBeNull();
      expect(fold.rows).toHaveLength(1);
      expect(fold.rows[0].sourceEventId).toBe(1);
    }

    expect(fold.rows).toEqual(displayEvents(log, RUNNING_JOB));
  });
});

describe('diagnostics', () => {
  it("marks a CLI's own debug line as a diagnostic, not as the owner's error", () => {
    // Claude Code lists this among an `error_during_execution` result's reasons.
    const text = '[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use';

    expect(toDisplayEvent(event(5, 'error', { subtype: 'error_during_execution', text }))).toEqual({
      kind: 'lifecycle',
      text,
      diagnostic: true,
      sourceEventId: 5,
    });
  });

  it('keeps the reasons the owner can read when a diagnostic comes with them', () => {
    const text = 'Reached maximum number of turns (8); [ede_diagnostic] result_type=assistant';

    // The diagnostic stays with the row, for the Detailed view to list.
    expect(toDisplayEvent(event(5, 'error', { text }))).toEqual({
      kind: 'lifecycle',
      text: 'Reached maximum number of turns (8)',
      diagnosticReasons: '[ede_diagnostic] result_type=assistant',
      sourceEventId: 5,
    });
  });

  it('marks the counts of failed calls as diagnostics: each call says so itself', () => {
    expect(
      toDisplayEvent(event(7, 'error', { detail: '1 tool call(s) failed', first: 'exit 1' })),
    ).toEqual({
      kind: 'lifecycle',
      text: '1 tool call(s) failed',
      diagnostic: true,
      sourceEventId: 7,
    });
    // The host now counts in real plurals; both forms are the same diagnostic.
    for (const detail of ['1 tool call failed', '3 tool calls failed']) {
      expect(toDisplayEvent(event(9, 'error', { detail, first: 'exit 1' }))).toEqual({
        kind: 'lifecycle',
        text: detail,
        diagnostic: true,
        sourceEventId: 9,
      });
    }
    expect(
      toDisplayEvent(event(8, 'lifecycle', { phase: 'shared_tool_errors_observed', count: 1 })),
    ).toEqual({
      kind: 'lifecycle',
      text: 'Some tools encountered errors',
      diagnostic: true,
      sourceEventId: 8,
    });
  });

  it('leaves an error the owner can act on as it was', () => {
    const text = 'Failed to authenticate. API Error: 403 This account has no active API key';

    expect(toDisplayEvent(event(5, 'error', { text }))).toEqual({
      kind: 'lifecycle',
      text,
      sourceEventId: 5,
    });
  });

  it('keeps when each milestone was recorded, for the setup row to time', () => {
    expect(
      toDisplayEvent(event(1, 'lifecycle', { phase: 'workspace_ready' }, '2026-12-19T10:00:15Z')),
    ).toEqual({
      kind: 'lifecycle',
      text: 'workspace_ready',
      at: '2026-12-19T10:00:15Z',
      sourceEventId: 1,
    });
  });
});
