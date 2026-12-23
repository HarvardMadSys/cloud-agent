import { describe, expect, it } from 'vitest';

import shared from '../../../../../../../tests/fixtures/goal_reports.json';
import type { AgentEvent, AgentThreadMessage, GoalTurn } from '../types';
import { goalReply, goalRows } from './goalReport';

const ROUND: GoalTurn = { round: 1 };
const REPORT = {
  version: 1,
  outcome: 'complete',
  reason: 'hello.txt says hello.',
  evidence: ['cat hello.txt: hello'],
};
/** `<x*3>` in the shared cases stands for `xxx`. */
const writtenOut = (text: string) =>
  text.replace(/<(.)\*(\d+)>/gu, (_, one: string, times: string) => one.repeat(Number(times)));
const block = (report: unknown = REPORT) =>
  `\`\`\`cloud-agent-goal-report\n${JSON.stringify(report)}\n\`\`\``;

describe('a goal round’s final message', () => {
  it('is its words, with the report read out of its end', () => {
    expect(goalReply(`I made the file.\n\n${block()}\n`, ROUND)).toEqual({
      text: 'I made the file.',
      report: { outcome: 'complete', reason: REPORT.reason, evidence: REPORT.evidence },
    });
  });

  it('is the reason it gives when it is nothing but the report', () => {
    expect(goalReply(block(), ROUND).text).toBe('hello.txt says hello.');
  });

  it('may report without evidence, and quote a fence in its reason', () => {
    const reason = 'The README ends in ``` now.';
    expect(
      goalReply(`Done.\n${block({ version: 1, outcome: 'needs_input', reason })}`, ROUND),
    ).toEqual({ text: 'Done.', report: { outcome: 'needs_input', reason, evidence: [] } });
  });

  // `tests/unit/test_goal_report.py` reads the same cases with the platform's parser.
  it.each(shared.cases.map((one) => [one.name, one] as const))(
    'is read as the platform reads it: %s',
    (_, { text, report }) => {
      const whole = writtenOut(text);
      const read = goalReply(whole, {});
      if (report === null) {
        expect(read).toEqual({ text: whole });
        return;
      }
      expect(read.report).toEqual({
        outcome: report.outcome,
        reason: writtenOut(report.reason),
        evidence: report.evidence.map(writtenOut),
      });
      expect(read.text).not.toContain('```');
    },
  );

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

  it.each(
    shared.cases
      .filter(({ text, report }) => report && writtenOut(text).length < 500)
      .map((one) => [one.name, writtenOut(one.text)] as const),
  )('never shows a part of a report that the platform reads: %s', (_, whole) => {
    const words = whole.slice(0, whole.indexOf('```'));
    for (let end = words.length; end <= whole.length; end += 1) {
      expect(goalReply(whole.slice(0, end), ROUND, true).text).toBe(words);
      expect(goalReply(whole.slice(0, end), { stopped: true }).text).not.toMatch(/version|{/);
    }
  });

  it('shows another code block as soon as its fence cannot be the report’s', () => {
    expect(goalReply('Run:\n```', ROUND, true).text).toBe('Run:\n');
    expect(goalReply('Run:\n```b', ROUND, true).text).toBe('Run:\n```b');
    expect(goalReply('Run:\n```c', ROUND, true).text).toBe('Run:\n');
    expect(goalReply('Run:\n```css\na {}', ROUND, true).text).toBe('Run:\n```css\na {}');
  });

  it('shows all of it once words follow the closed block, or a second block begins', () => {
    const text = `Done.\n\n${block()}`;
    expect(goalReply(`${text}\n \n`, ROUND, true).text).toBe('Done.\n\n');
    expect(goalReply(`${text}\n\nOne`, ROUND, true)).toEqual({ text: `${text}\n\nOne` });
    const twice = `${text.slice(0, -4)}\n${block()}`;
    expect(goalReply(twice, ROUND, true)).toEqual({ text: twice });
  });

  it('does not hold back inline code or a new line', () => {
    expect(goalReply('Run `make`', ROUND, true).text).toBe('Run `make`');
    expect(goalReply('Run it.\n', ROUND, true).text).toBe('Run it.\n');
  });
});

describe('a message whose turn was stopped', () => {
  const words = 'I made the file.\n\n';
  const whole = `${words}${block()}`;

  it.each([
    ['the round had no report on record', { reportParse: 'absent' }],
    ['nothing is on record', { stopped: true }],
  ] as const)('keeps a block without its end held back when %s', (_, reading) => {
    for (const end of [words.length + 4, words.length + 20, words.length + 60, whole.length - 3]) {
      expect(goalReply(whole.slice(0, end), reading)).toEqual({ text: words });
    }
  });

  // What the agent wrote for the reader must not vanish with a block that is no report.
  it.each([
    ['words follow what stands for one', '{...}\nThen I will delete the branch. Confirm?'],
    ['words follow a whole one', `${JSON.stringify(REPORT)}\nThen I will go on. Confirm?`],
    ['words stand in it', 'Then I will delete the branch. Confirm?'],
    ['words stand in its braces', '{ Then I will delete the branch. Confirm?'],
    ['a line ends inside a text of it', '{"version":1,"reason":"It says\nhello. Confirm?'],
    ['it holds another object', '{"version":1,"reason":{"text":"It says hel'],
    ['it closes with too many backticks', `${JSON.stringify(REPORT)}\n\`\`\`\``],
  ])('shows a block without its end that is no report: %s', (_, body) => {
    const text = `Use this:\n\`\`\`cloud-agent-goal-report\n${body}`;
    expect(goalReply(text, { stopped: true }, true)).toEqual({ text });
    expect(goalReply(text, { stopped: true })).toEqual({ text });
    expect(goalReply(text, { reportParse: 'absent' })).toEqual({ text });
    expect(goalReply(text, ROUND, true)).toEqual({ text });
  });

  it('gives a report it still finished to the reader', () => {
    expect(goalReply(whole, { stopped: true }, true).report?.reason).toBe(REPORT.reason);
  });

  it('keeps the end of another code block', () => {
    const text = 'Run:\n```sh\nmake\n```';
    expect(goalReply(text, { reportParse: 'absent' })).toEqual({ text });
    expect(goalReply(text, { stopped: true }, true)).toEqual({ text });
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

  it('stay as they are on an owner’s turn without a goal, whatever it says', () => {
    const turn = { events: [said(text)], messages: [stored(1, text)] };
    const rows = goalRows(turn);
    expect(rows.events).toBe(turn.events);
    expect(rows.messages).toBe(turn.messages);
  });

  it('lose the report from the final message alone, and give it to the note', () => {
    const rows = goalRows({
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

  it('lose the report from an owner’s reply under a goal, which carries it itself', () => {
    const report = { outcome: 'complete', reason: REPORT.reason, evidence: REPORT.evidence };
    const own = { ...said(text), underGoal: true } as AgentEvent;
    const copy = { ...stored(1, text), underGoal: true };
    const rows = goalRows({ events: [said(text), own], messages: [copy] });
    expect(rows.events).toEqual([said(text), { ...own, text: 'Done.', report }]);
    expect(rows.messages).toEqual([{ ...copy, content: 'Done.', report }]);
    expect(rows.goalTurn).toBeUndefined();
    // Only what the last message says at its end is the turn's report.
    const earlier = { events: [own, said('Bye.')], messages: [] };
    expect(goalRows(earlier).events).toEqual(earlier.events);
  });

  it('have no row for an answer that so far is only the report', () => {
    const written = goalRows({
      events: [said(block().slice(0, 40), true)],
      messages: [],
      goalTurn: ROUND,
    });
    expect(written.events).toEqual([]);
  });

  it('leave a long stored reply to be read with its end', () => {
    const cut = { ...stored(1, text.slice(0, 20)), contentTruncated: true, nextOffset: 20 };
    const reading = { stopped: false, content: cut.content };
    const round = goalRows({ events: [], messages: [cut], goalTurn: { reportDetail: 'Made it.' } });
    expect(round.messages).toEqual([{ ...cut, content: 'Done.\n\n', unreadReport: reading }]);
    const own = { ...cut, underGoal: true };
    expect(goalRows({ events: [], messages: [own] }).messages).toEqual([
      { ...own, content: 'Done.\n\n', unreadReport: reading },
    ]);
    // Without any words so far, the reason on record stands in for them.
    const bare = { ...cut, content: block().slice(0, 40) };
    const shown = goalRows({
      events: [],
      messages: [bare],
      goalTurn: { reportDetail: 'Made it.' },
    });
    expect(shown.messages[0]).toMatchObject({
      content: 'Made it.',
      unreadReport: { content: bare.content },
    });
  });
});
