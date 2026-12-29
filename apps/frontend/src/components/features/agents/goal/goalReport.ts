// The report at the end of the last message of a turn under a goal. It is for the platform, which
// reads it out of the message (`application/goals/report.py`), so Chat shows the message without it.

import { isActiveJobState, isSuccessfulState } from '../conversationJob';
import type {
  AgentEvent,
  AgentJobState,
  AgentThreadMessage,
  GoalReport,
  GoalTurn,
  ReportReading,
} from '../types';

// The platform's own names and limits: what it refuses stays in the message.
const FENCE = '```cloud-agent-goal-report';
const VERSION = 1;
const MAX_BYTES = 8192;
const MAX_REASON = 2000;
const MAX_ITEMS = 8;
const MAX_ITEM = 1000;
const FIELDS = new Set(['version', 'outcome', 'reason', 'evidence']);

/** Text that says something in at most `most` characters, counted as the platform counts them. */
function isText(value: unknown, most: number): value is string {
  return typeof value === 'string' && value.trim() !== '' && [...value].length <= most;
}

/**
 * How many keys the JSON of an object of texts names. `JSON.parse` keeps one of a repeated key's
 * values, and the platform refuses such a report.
 */
function keysNamed(payload: string): number {
  const strings = payload.matchAll(/"(?:[^"\\]|\\.)*"(\s*:)?/g);
  return [...strings].filter(([, colon]) => colon !== undefined).length;
}

/** The report in the block's JSON, or undefined for anything else. */
function reportOf(payload: string): GoalReport | undefined {
  if (new TextEncoder().encode(payload).length > MAX_BYTES) return undefined;
  let value: unknown;
  try {
    value = JSON.parse(payload);
  } catch {
    return undefined;
  }
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return undefined;
  const keys = Object.keys(value);
  if (keys.some((key) => !FIELDS.has(key)) || keysNamed(payload) !== keys.length) return undefined;
  const { version, outcome, reason, evidence } = value as Record<string, unknown>;
  if (version !== VERSION || (outcome !== 'complete' && outcome !== 'needs_input'))
    return undefined;
  const items = evidenceOf(evidence ?? []);
  if (!isText(reason, MAX_REASON) || !items) return undefined;
  return { outcome, reason: reason.trim(), evidence: items };
}

function evidenceOf(items: unknown): string[] | undefined {
  if (!Array.isArray(items) || items.length > MAX_ITEMS) return undefined;
  return items.every((item) => isText(item, MAX_ITEM))
    ? items.map((item) => item.trim())
    : undefined;
}

/**
 * Where a fence that may be the beginning of the report's begins at the end of `text`, or its
 * length. In a text that is not `growing`, three backticks alone may as well end a code block.
 */
function fenceBegun(text: string, growing: boolean): number {
  const at = Math.max(text.lastIndexOf('\n') + 1, text.lastIndexOf('```'));
  const begun = text.slice(at);
  return FENCE.startsWith(begun) && (growing || begun.length > 3) ? at : text.length;
}

/** Where the block's closing fence is: alone on its line, since a JSON string may hold others. */
function closingFence(body: string): number {
  for (const match of body.matchAll(/```(?=([^\S\n]*(?:\n|$))|)/g)) {
    if (match[1] !== undefined) return match.index;
  }
  return -1;
}

/**
 * What of a report's block may still become one: nothing, or the beginning of a JSON object of
 * texts, perhaps with a part of the closing fence. Its other values are a number and null.
 */
const UNFINISHED =
  /^\s*(?:\{(?:[\s[\]:,\dnul]|"(?:[^"\\\n]|\\.)*")*(?:"(?:[^"\\\n]|\\.)*\\?|\}\s*`{0,2})?)?$/;

/**
 * `text` without the report it ends with. Where the text is `cut` off, as while it is `growing`,
 * the beginning of one is left out too. Anything else in the block was written for the reader.
 */
function splitReport(
  text: string,
  { cut, growing }: { cut: boolean; growing: boolean },
): { text: string; report?: GoalReport } {
  const start = text.indexOf(FENCE);
  if (start === -1) return { text: cut ? text.slice(0, fenceBegun(text, growing)) : text };
  const [opening] = text.slice(start).split('\n', 1);
  if (opening.trimEnd() !== FENCE || text.includes(FENCE, start + 1)) return { text };
  const words = text.slice(0, start);
  const body = text.slice(start + opening.length + 1);
  if (cut && UNFINISHED.test(body)) return { text: words };
  const close = closingFence(body);
  if (close === -1 || body.slice(close + 3).trim()) return { text };
  if (growing) return { text: words };
  const report = reportOf(body.slice(0, close));
  return report ? { text: words.trimEnd(), report } : { text };
}

/**
 * The words of a turn's last message, and the report it ended with. A message that is nothing but
 * the report reads as the reason the agent gave in it. What the platform refuses as a report stays
 * as the agent wrote it.
 */
export function goalReply(
  text: string,
  { reportParse, stopped = false }: ReportReading,
  written = false,
): { text: string; report?: GoalReport } {
  if (reportParse === 'invalid' || reportParse === 'unavailable') return { text };
  const reply = splitReport(text, {
    // The platform found no report: a Stop came before the end of the block, if there was one.
    cut: written || stopped || reportParse === 'absent',
    growing: written && !stopped,
  });
  return reply.report && !reply.text ? { ...reply, text: reply.report.reason } : reply;
}

interface GoalRows {
  events: AgentEvent[];
  messages: AgentThreadMessage[];
  goalTurn?: GoalTurn;
}

interface ReadRows<Row> {
  rows: Row[];
  report?: GoalReport;
}

/**
 * A turn's rows as Chat shows them. Under a goal, the last message loses its report, which goes to
 * the note that an automatic round opens with, or stays with the reply in an owner's turn. Every
 * other turn's rows are returned as they are.
 */
export function goalRows({
  events,
  messages,
  goalTurn,
  state,
}: GoalRows & { state?: AgentJobState }): GoalRows {
  const reading: ReportReading = {
    ...(goalTurn?.reportParse ? { reportParse: goalTurn.reportParse } : {}),
    stopped: state !== undefined && !isActiveJobState(state) && !isSuccessfulState(state),
  };
  const logged = loggedReply(events, reading, goalTurn);
  const stored = storedReply(messages, reading, goalTurn);
  const rows = { events: logged.rows, messages: stored.rows };
  const report = logged.report ?? stored.report;
  if (!goalTurn || !report) return { ...rows, goalTurn };
  // The job's record has no evidence, and nothing of what a stopped round reported.
  const reportDetail = goalTurn.reportDetail ?? report.reason;
  return { ...rows, goalTurn: { ...goalTurn, reportDetail, evidence: report.evidence } };
}

function replaced<T>(rows: readonly T[], index: number, ...by: T[]): T[] {
  return [...rows.slice(0, index), ...by, ...rows.slice(index + 1)];
}

function loggedReply(
  rows: AgentEvent[],
  reading: ReportReading,
  goalTurn: GoalTurn | undefined,
): ReadRows<AgentEvent> {
  const last = rows.findLastIndex((row) => row.kind === 'message');
  const event = rows[last];
  if (event?.kind !== 'message' || !(goalTurn || event.underGoal)) return { rows };
  const { text, report } = goalReply(event.text, reading, event.streaming);
  if (text === event.text) return { rows };
  // An answer that so far is nothing but the report has no row yet.
  if (!text.trim()) return { rows: replaced(rows, last) };
  const shown = { ...event, text, ...(report && !goalTurn ? { report } : {}) };
  return { rows: replaced(rows, last, shown), report };
}

function storedReply(
  rows: AgentThreadMessage[],
  reading: ReportReading,
  goalTurn: GoalTurn | undefined,
): ReadRows<AgentThreadMessage> {
  const last = rows.findLastIndex((row) => row.role === 'assistant');
  const message = rows[last];
  if (!message || !(goalTurn || message.underGoal)) return { rows };
  if (message.contentTruncated) {
    // The rest is read on request (`ThreadTurn`), and the report is at its end.
    const { text } = goalReply(message.content, reading, true);
    const content = text.trim() ? text : (goalTurn?.reportDetail ?? '');
    const unreadReport = { ...reading, content: message.content };
    return { rows: replaced(rows, last, { ...message, content, unreadReport }) };
  }
  const { text, report } = goalReply(message.content, reading);
  if (text === message.content) return { rows };
  if (!text.trim()) return { rows: replaced(rows, last) };
  const shown = { ...message, content: text, ...(report && !goalTurn ? { report } : {}) };
  return { rows: replaced(rows, last, shown), report };
}
