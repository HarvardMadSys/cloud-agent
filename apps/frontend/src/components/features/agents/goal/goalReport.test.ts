import { describe, expect, it } from 'vitest';

import type { AgentEvent, AgentThreadMessage, GoalTurn } from '../types';
import { goalReply, goalRoundRows } from './goalReport';

const ROUND: GoalTurn = { round: 1 };
const REPORT = {
  version: 1,
  outcome: 'complete',
  reason: 'hello.txt says hello.',
  evidence: ['cat hello.txt: hello'],
};
const block = (report: unknown = REPORT) =>
  `\`\`\`cloud-agent-goal-report\n${JSON.stringify(report)}\n\`\`\``;

describe('a goal round’s final message', () => {
  it('is its words, with the report read out of its end', () => {
    expect(goalReply(`I made the file.\n\n${block()}\n`, ROUND)).toEqual({
      text: 'I made the file.',
      report: { reason: REPORT.reason, evidence: REPORT.evidence },
    });
  });

  it('is the reason it gives when it is nothing but the report', () => {
    expect(goalReply(block(), ROUND).text).toBe('hello.txt says hello.');
  });

  it('may report without evidence, and quote a fence in its reason', () => {
    const reason = 'The README ends in ``` now.';
    expect(
      goalReply(`Done.\n${block({ version: 1, outcome: 'needs_input', reason })}`, ROUND),
    ).toEqual({ text: 'Done.', report: { reason, evidence: [] } });
  });

  it.each([
    ['other JSON', `Here is the file:\n\n\`\`\`json\n${JSON.stringify(REPORT)}\n\`\`\``],
    ['the same JSON without its fence', `Done.\n\n${JSON.stringify(REPORT)}`],
    ['another fence whose name starts the same', '```cloud-agent-goal-report-v2\n{}\n```'],
    ['the name of the fence in prose', 'It must end in ```cloud-agent-goal-report``` to count.'],
    ['words after the block', `${block()}\n\nOne more thing.`],
    ['two blocks', `${block()}\n${block()}`],
    ['a block that was cut off', block().slice(0, 60)],
    ['JSON that does not parse', '```cloud-agent-goal-report\n{"version":1,\n```'],
    ['an unknown field', block({ ...REPORT, confidence: 1 })],
    ['another version', block({ ...REPORT, version: 2 })],
    ['another outcome', block({ ...REPORT, outcome: 'working' })],
    ['no reason', block({ ...REPORT, reason: ' ' })],
    ['evidence that is not text', block({ ...REPORT, evidence: [1] })],
  ])('keeps %s', (_, text) => {
    expect(goalReply(text, ROUND)).toEqual({ text });
  });

  it.each(['invalid', 'unavailable'] as const)(
    'keeps a block the platform recorded as %s',
    (reportParse) => {
      const text = `Done.\n\n${block()}`;
      expect(goalReply(text, { ...ROUND, reportParse })).toEqual({ text });
    },
  );
});

describe('a goal round’s message while it is written', () => {
  it('never shows any part of the report, wherever a piece ends', () => {
    const words = 'I made the file.\n\n';
    const whole = `${words}${block()}`;
    for (let end = words.length; end <= whole.length; end += 1) {
      expect(goalReply(whole.slice(0, end), ROUND, true).text).toBe(words);
    }
  });

  it('shows another code block as soon as its fence cannot be the report’s', () => {
    expect(goalReply('Run:\n```', ROUND, true).text).toBe('Run:\n');
    expect(goalReply('Run:\n```b', ROUND, true).text).toBe('Run:\n```b');
    expect(goalReply('Run:\n```c', ROUND, true).text).toBe('Run:\n');
    expect(goalReply('Run:\n```css\na {}', ROUND, true).text).toBe('Run:\n```css\na {}');
  });

  it('does not hold back inline code or a new line', () => {
    expect(goalReply('Run `make`', ROUND, true).text).toBe('Run `make`');
    expect(goalReply('Run it.\n', ROUND, true).text).toBe('Run it.\n');
  });
});

describe('the rows of a turn', () => {
  const said = (text: string, streaming?: boolean): AgentEvent => ({
    kind: 'message',
    text,
    ...(streaming ? { streaming } : {}),
  });
  const stored = (id: number, content: string): AgentThreadMessage => ({
    id,
    role: 'assistant',
    content,
    jobId: 'ajob_2',
  });
  const text = `Done.\n\n${block()}`;

  it('stay as they are on a turn a person started, whatever it says', () => {
    const turn = { events: [said(text)], messages: [stored(1, text)] };
    expect(goalRoundRows(turn)).toBe(turn);
  });

  it('lose the report from the final message alone, and give it to the note', () => {
    const rows = goalRoundRows({
      events: [said(text), { kind: 'lifecycle', text: 'published' }, said(text)],
      messages: [stored(1, text), stored(2, text)],
      goalTurn: ROUND,
    });
    expect(rows.events).toEqual([
      said(text),
      { kind: 'lifecycle', text: 'published' },
      said('Done.'),
    ]);
    expect(rows.messages.map((message) => message.content)).toEqual([text, 'Done.']);
    expect(rows.goalTurn).toEqual({
      round: 1,
      reportDetail: REPORT.reason,
      evidence: REPORT.evidence,
    });
  });

  it('have no row for an answer that so far is only the report', () => {
    const written = goalRoundRows({
      events: [said(block().slice(0, 40), true)],
      messages: [],
      goalTurn: ROUND,
    });
    expect(written.events).toEqual([]);
  });

  it('leave a long stored reply to be read with its end', () => {
    const cut = { ...stored(1, text.slice(0, 20)), contentTruncated: true, nextOffset: 20 };
    const rows = goalRoundRows({ events: [], messages: [cut], goalTurn: ROUND });
    expect(rows.messages).toEqual([{ ...cut, goalTurn: ROUND }]);
  });
});
