import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  describeConversationTurns,
  describeCurrentTurn,
  describeHistoryTurns,
  eventBlockKey,
  messageBlockKey,
  previewText,
  PROMPT_PREVIEW_LIMIT,
  sameNavigationEntries,
  toNavigationEntry,
} from './conversationTurnNavigation';
import type { AgentEvent, AgentHistoryTurn, AgentThreadMessage } from '../types';
import { displayJob } from '@/test/displayJob';

function message(
  id: number,
  role: 'user' | 'assistant',
  content: string,
  jobId: string,
): AgentThreadMessage {
  return { id, role, content, jobId };
}

function historyTurn(
  jobId: string,
  turnNo: number,
  messages: AgentThreadMessage[],
  events: AgentEvent[],
  forkable = false,
  state: AgentHistoryTurn['state'] = 'done',
): AgentHistoryTurn {
  return { jobId, turnNo, state, forkable, messages, events };
}

describe('previewText', () => {
  it('collapses whitespace and trims', () => {
    expect(previewText('  Fix the\n\n  timeout   regression  ', PROMPT_PREVIEW_LIMIT)).toBe(
      'Fix the timeout regression',
    );
  });

  it('never cuts a grapheme cluster in half', () => {
    // A ZWJ family is one character to a reader and four code points to a string.
    const family = '\u{1F468}\u200D\u{1F469}\u200D\u{1F467}\u200D\u{1F466}';
    expect(previewText(family.repeat(60), PROMPT_PREVIEW_LIMIT)).toBe(
      `${family.repeat(PROMPT_PREVIEW_LIMIT - 1)}…`,
    );
    // A combining acute accent is part of the character it sits on.
    expect(previewText('e\u0301'.repeat(60), 10)).toBe(`${'e\u0301'.repeat(9)}…`);
  });

  it('keeps a long non-ASCII reply that fits, and clips the one that does not', () => {
    // The budget boundary on the path that has to cluster: exactly at the
    // limit is not clipped, one character past it is.
    const fifty = '中'.repeat(PROMPT_PREVIEW_LIMIT);
    expect(previewText(fifty, PROMPT_PREVIEW_LIMIT)).toBe(fifty);
    expect(previewText(`${fifty}中`, PROMPT_PREVIEW_LIMIT)).toBe(
      `${'中'.repeat(PROMPT_PREVIEW_LIMIT - 1)}…`,
    );
  });

  it('collapses whitespace in a long reply without spending the whole budget on it', () => {
    const reply = `${'中'.repeat(20)}${' '.repeat(500)}${'文'.repeat(20)}`;
    expect(previewText(reply, PROMPT_PREVIEW_LIMIT)).toBe(`${'中'.repeat(20)} ${'文'.repeat(20)}`);
  });
});

describe('describeConversationTurns', () => {
  const earlier = historyTurn(
    'ajob_0',
    2,
    [message(1, 'user', 'Earlier question', 'ajob_0')],
    [
      { kind: 'message', text: 'Earlier answer', attemptNo: 1, spanId: '1:4' },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'pytest',
        resultState: 'received',
        attemptNo: 1,
        spanId: '1:5',
      },
    ],
  );

  it('carries each turn’s files with its prompt', () => {
    const files = [{ path: 'style_guide.md', sizeBytes: 2048 }];
    const job = displayJob({
      historyTurns: [{ ...earlier, attachments: files }],
      attachments: [{ path: 'data.csv', sizeBytes: 12 }],
    });
    const [stored, current] = describeConversationTurns(job);
    expect(stored.attachments).toEqual(files);
    expect(current.attachments).toEqual([{ path: 'data.csv', sizeBytes: 12 }]);
    expect(describeCurrentTurn(displayJob()).attachments).toBeUndefined();
    expect(describeHistoryTurns({ historyTurns: [earlier] })[0].attachments).toBeUndefined();
  });

  it('renders one turn per job, however many attempts it ran', () => {
    const job = displayJob({
      state: 'running',
      historyTurns: [earlier],
      attempts: [
        { no: 1, status: 'superseded' },
        { no: 2, status: 'live' },
      ],
      currentAttemptNo: 2,
      events: [
        { kind: 'message', text: 'first try', attemptNo: 1, spanId: '1:9' },
        { kind: 'message', text: 'second try', attemptNo: 2, spanId: '1:10' },
      ],
    });
    const entries = describeConversationTurns(job).map((turn) =>
      toNavigationEntry(turn, { attemptNo: 2, currentAttemptNo: 2 }),
    );
    expect(entries).toHaveLength(2);
    expect(entries[1].responsePreview).toBe('');
  });

  it('separates the stored turns, listed first, from the one being written, listed last', () => {
    // The split is what lets a page hold onto the stored replies while a run
    // streams into the newest turn.
    const job = displayJob({ historyTurns: [earlier], turnNo: 3 });
    expect(describeHistoryTurns(job).map((turn) => turn.key)).toEqual(['ajob_0']);
    expect(describeCurrentTurn(job).key).toBe('ajob_1');
    expect(describeHistoryTurns(displayJob())).toEqual([]);
    const turns = describeConversationTurns(job);
    expect(turns.map((turn) => turn.key)).toEqual(['ajob_0', 'ajob_1']);
    expect(turns.map((turn) => turn.isCurrent)).toEqual([false, true]);
    expect(turns.map((turn) => turn.displayNo)).toEqual([2, 3]);
  });

  it('filters a flat job by the selected attempt too', () => {
    // No turn split does not mean no attempts: the transcript still shows one.
    const job = displayJob({
      state: 'failed',
      events: [
        { kind: 'message', text: 'first try', attemptNo: 1, spanId: '1:9' },
        { kind: 'message', text: 'second try', attemptNo: 2, spanId: '1:10' },
      ],
    });
    expect(
      describeCurrentTurn(job, { attemptNo: 1 }).events.map((row) =>
        row.kind === 'message' ? row.text : row.kind,
      ),
    ).toEqual(['first try']);
    expect(describeCurrentTurn(job, { attemptNo: 1 }).lastResponse).toBe('first try');
  });

  it('renders a durable reply even when it carries no prompt of its own', () => {
    const job = displayJob({
      historyTurns: [earlier],
      historyIncludesPrompt: false,
      turnNo: 3,
      prompt: 'Copied prompt',
      threadMessages: [message(9, 'assistant', 'Copied answer', 'ajob_1')],
    });
    const current = describeCurrentTurn(job);
    expect(current.events).toEqual([]);
    expect(current.messages.map((row) => row.content)).toEqual(['Copied answer']);
    expect(current.promptCard).toBe('Copied prompt');
    expect(current.lastResponse).toBe('');
  });

  it('reports a stored turn outcome the thread actually recorded', () => {
    const failed = historyTurn(
      'ajob_0',
      1,
      [message(1, 'user', 'Earlier question', 'ajob_0')],
      [],
      false,
      'failed',
    );
    const entries = describeConversationTurns(displayJob({ historyTurns: [failed] })).map((turn) =>
      toNavigationEntry(turn),
    );
    expect(entries[0].state).toBe('failed');
  });

  it('withholds the reply of a stored turn that is still running', () => {
    // The previous turn can still be running behind a queued one.
    const live = historyTurn(
      'ajob_0',
      1,
      [message(1, 'user', 'Earlier question', 'ajob_0')],
      [{ kind: 'message', text: 'still typing', attemptNo: 1, spanId: '1:8' }],
      false,
      'running',
    );
    const entries = describeConversationTurns(displayJob({ historyTurns: [live] })).map((turn) =>
      toNavigationEntry(turn),
    );
    expect(entries[0].state).toBe('running');
    expect(entries[0].responsePreview).toBe('');
  });

  it('keeps a forked turn in the durable copy the transcript renders', () => {
    // A fork copies messages without an event log, so the prompt lives in the message list.
    const job = displayJob({
      historyTurns: [earlier],
      historyIncludesPrompt: true,
      turnNo: 3,
      prompt: 'Copied prompt',
      threadMessages: [
        message(7, 'user', 'Copied prompt', 'ajob_1'),
        message(8, 'assistant', 'Copied answer', 'ajob_1'),
      ],
    });
    const turns = describeConversationTurns(job);
    const current = turns[1];
    expect(current.promptCard).toBeNull();
    expect(current.prompt).toBe('Copied prompt');
    expect(current.lastResponse).toBe('Copied answer');
    expect(current.events).toEqual([]);
  });

  it('falls back to durable assistant messages when a stored turn has no event messages', () => {
    const copied = historyTurn(
      'ajob_0',
      1,
      [
        message(1, 'user', 'Old question', 'ajob_0'),
        message(2, 'assistant', 'Old answer', 'ajob_0'),
      ],
      [{ kind: 'lifecycle', text: 'started', attemptNo: 1, spanId: '1:3' }],
    );
    const turn = describeConversationTurns(displayJob({ historyTurns: [copied] }))[0];
    expect(turn.fallbackResponses.map((row) => row.id)).toEqual([2]);
    expect(turn.lastResponse).toBe('Old answer');
  });

  it('opens a turn with its prompt and reads a message sent into it where it arrived', () => {
    const sentInto = { ...message(3, 'user', 'also check the docs', 'ajob_0'), midTurn: true };
    const withEvents = historyTurn(
      'ajob_0',
      1,
      [message(1, 'user', 'Old question', 'ajob_0'), sentInto],
      [
        { kind: 'message', text: 'Looking', spanId: '1:4' },
        { kind: 'user_message', text: 'also check the docs', spanId: '1:5' },
        { kind: 'message', text: 'Checked the docs too', spanId: '1:6' },
      ],
    );
    const inline = describeConversationTurns(displayJob({ historyTurns: [withEvents] }))[0];
    // The event log shows it in place; the durable row is not drawn again.
    expect(inline.fallbackResponses).toEqual([]);
    expect(inline.prompt).toBe('Old question');

    const copied = historyTurn(
      'ajob_0',
      1,
      [
        message(1, 'user', 'Old question', 'ajob_0'),
        message(2, 'assistant', 'Looking', 'ajob_0'),
        sentInto,
        message(4, 'assistant', 'Checked the docs too', 'ajob_0'),
      ],
      [],
    );
    const fallback = describeConversationTurns(displayJob({ historyTurns: [copied] }))[0];
    // Without a log, the durable rows after the prompt keep their order.
    expect(fallback.fallbackResponses.map((row) => row.id)).toEqual([2, 3, 4]);
    expect(fallback.prompt).toBe('Old question');
    expect(fallback.lastResponse).toBe('Checked the docs too');
  });

  it('draws a message sent into the newest turn once, where its log placed it', () => {
    // The stored copy holds the message sent into the turn, which the log also shows where the
    // turn took it.
    const prompt = message(7, 'user', 'Current task', 'ajob_1');
    const sentInto = { ...message(8, 'user', 'also check the docs', 'ajob_1'), midTurn: true };
    const steer: AgentEvent = {
      kind: 'user_message',
      text: 'also check the docs',
      attemptNo: 1,
      spanId: '1:9',
    };
    const stored = {
      historyTurns: [earlier],
      historyIncludesPrompt: true,
      state: 'cancelled' as const,
      turnNo: 3,
      threadMessages: [prompt, sentInto],
    };
    const inLog = describeCurrentTurn(displayJob({ ...stored, events: [steer] }));
    expect(inLog.messages.map((row) => row.id)).toEqual([7]);
    expect(inLog.events.map((row) => row.kind)).toEqual(['user_message']);
    // Without that row in the log, the stored copy is the only place it shows.
    const copyOnly = describeCurrentTurn(displayJob({ ...stored, events: [] }));
    expect(copyOnly.messages.map((row) => row.id)).toEqual([7, 8]);

    // The flat shape lists every turn's messages; only this turn's copy goes.
    const older = { ...message(2, 'user', 'and the tests', 'ajob_0'), midTurn: true };
    const flat = describeCurrentTurn(
      displayJob({
        state: 'cancelled',
        threadMessages: [message(1, 'user', 'Earlier question', 'ajob_0'), older, prompt, sentInto],
        events: [steer],
      }),
    );
    expect(flat.messages.map((row) => row.id)).toEqual([1, 2, 7]);
  });

  it('keeps what a failed run produced, and says it failed', () => {
    const job = displayJob({
      state: 'failed',
      events: [{ kind: 'message', text: 'partial answer', attemptNo: 1, spanId: '1:2' }],
    });
    const entries = describeConversationTurns(job).map((turn) => toNavigationEntry(turn));
    expect(entries[0].responsePreview).toBe('partial answer');
    expect(entries[0].state).toBe('failed');
  });

  it('filters the current preview by the attempt the transcript shows', () => {
    const job = displayJob({
      historyTurns: [earlier],
      state: 'failed',
      currentAttemptNo: 2,
      events: [
        { kind: 'message', text: 'first try', attemptNo: 1, spanId: '1:9' },
        { kind: 'message', text: 'second try', attemptNo: 2, spanId: '1:10' },
      ],
    });
    const entries = describeConversationTurns(job, { attemptNo: 1, currentAttemptNo: 2 }).map(
      (turn) => toNavigationEntry(turn, { attemptNo: 1, currentAttemptNo: 2 }),
    );
    expect(entries[1].responsePreview).toBe('first try');
    expect(entries[1].previewAttemptNo).toBe(1);
  });

  it('does not claim an attempt is old without a current attempt to compare', () => {
    const job = displayJob({
      state: 'failed',
      events: [{ kind: 'message', text: 'only try', attemptNo: 1, spanId: '1:9' }],
    });
    const entries = describeConversationTurns(job, { attemptNo: 1 }).map((turn) =>
      toNavigationEntry(turn, { attemptNo: 1 }),
    );
    expect(entries[0].previewAttemptNo).toBeUndefined();
  });

  it('draws one flat turn for a job with no reconstructed history', () => {
    const job = displayJob({
      threadMessages: [message(1, 'user', 'Only question', 'ajob_1')],
      state: 'needs_review',
      events: [{ kind: 'message', text: 'Only answer', attemptNo: 1, spanId: '1:2' }],
    });
    const turns = describeConversationTurns(job);
    expect(turns).toHaveLength(1);
    expect(turns[0].promptCard).toBe('Fix the issue');
    expect(turns[0].lastResponse).toBe('Only answer');
  });

  it('keeps a mark for a turn that has nothing to show yet', () => {
    const job = displayJob({ historyTurns: [earlier], state: 'queued', events: [] });
    const entries = describeConversationTurns(job).map((turn) => toNavigationEntry(turn));
    expect(entries).toHaveLength(2);
    expect(entries[1]).toMatchObject({ promptPreview: 'Fix the issue', state: 'queued' });
    expect(entries[1].responsePreview).toBe('');
  });
});

describe('DOM identity', () => {
  it('names rows by their messages and spans, not their position', () => {
    expect(messageBlockKey('ajob_1', 12)).toBe('ajob_1:m12');
    const withSpan: AgentEvent = { kind: 'message', text: 'a', spanId: '1:42' };
    const withoutSpan: AgentEvent = { kind: 'message', text: 'a' };
    expect(eventBlockKey('ajob_1', withSpan, 3)).toBe('ajob_1:e1:42');
    expect(eventBlockKey('ajob_1', withSpan, 4)).toBe('ajob_1:e1:42');
    // A row without a span falls back to its position, which is the only
    // identity it has.
    expect(eventBlockKey('ajob_1', withoutSpan, 3)).toBe('ajob_1:ei3');
  });
});

describe('sameNavigationEntries', () => {
  const entry = (
    key: string,
    promptPreview: string,
    overrides: Partial<ReturnType<typeof toNavigationEntry>> = {},
  ) => ({
    ...toNavigationEntry(describeCurrentTurn(displayJob({ id: key }))),
    key,
    promptPreview,
    ...overrides,
  });

  it('accepts the marks it was already showing', () => {
    const one = [entry('ajob_1', 'Do the thing')];
    const other = [entry('ajob_1', 'Do the thing')];
    expect(one).not.toBe(other);
    expect(sameNavigationEntries(one, other)).toBe(true);
    expect(sameNavigationEntries([], [])).toBe(true);
  });

  it('rejects any mark that would render differently', () => {
    const base = [entry('ajob_1', 'Do the thing')];
    expect(sameNavigationEntries(base, [entry('ajob_1', 'Do another thing')])).toBe(false);
    expect(
      sameNavigationEntries(base, [entry('ajob_1', 'Do the thing', { state: 'failed' })]),
    ).toBe(false);
    expect(
      sameNavigationEntries(base, [entry('ajob_1', 'Do the thing', { previewAttemptNo: 1 })]),
    ).toBe(false);
    expect(sameNavigationEntries(base, [entry('ajob_2', 'Do the thing')])).toBe(false);
    expect(sameNavigationEntries(base, [...base, entry('ajob_2', 'And then')])).toBe(false);
  });

  it('rejects a mark whose reply arrived while its turn was running', () => {
    // The one field that changes without the turn list moving: a running turn
    // settles and its reply becomes previewable.
    const running = [
      toNavigationEntry(describeCurrentTurn(displayJob({ id: 'ajob_1', state: 'running' }))),
    ];
    const settled = [
      toNavigationEntry(
        describeCurrentTurn(
          displayJob({
            id: 'ajob_1',
            state: 'done',
            events: [{ kind: 'message', text: 'the answer', attemptNo: 1, spanId: '1:3' }],
          }),
        ),
      ),
    ];
    expect(sameNavigationEntries(running, settled)).toBe(false);
  });
});

describe('previewText work is bounded by the budget', () => {
  afterEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
  });

  it('stops reading a reply once the budget is full', async () => {
    // Pins the bound on how much of a long reply is clustered, not a wall-clock threshold, so it
    // cannot flake.
    const original = Intl.Segmenter;
    let read = 0;
    class CountingSegmenter {
      segment(text: string) {
        return {
          *[Symbol.iterator]() {
            for (let index = 0; index < text.length; index += 1) {
              read = index + 1;
              yield { segment: text[index], index, input: text };
            }
          },
        };
      }
    }
    Object.defineProperty(Intl, 'Segmenter', {
      value: CountingSegmenter,
      configurable: true,
      writable: true,
    });
    vi.resetModules();

    try {
      const fresh = await import('./conversationTurnNavigation');
      const reply = '这是一个很长的回复。'.repeat(5000);
      read = 0;

      const preview = fresh.previewText(reply, 120);

      expect([...preview]).toHaveLength(120);
      expect(preview.endsWith('…')).toBe(true);
      // One character past the budget is enough to know the ellipsis is honest.
      expect(read).toBeGreaterThanOrEqual(120);
      expect(read).toBeLessThanOrEqual(130);
    } finally {
      Object.defineProperty(Intl, 'Segmenter', {
        value: original,
        configurable: true,
        writable: true,
      });
    }
  });
});
