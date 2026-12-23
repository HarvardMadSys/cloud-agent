// The report a goal round's final message ends with. It is for the platform, which reads it out of
// the message (`goals/report.py`), so Chat shows the message without it.

import type { AgentEvent, AgentThreadMessage, GoalTurn } from '../types';

const FENCE = '```cloud-agent-goal-report';
const FIELDS = new Set(['version', 'outcome', 'reason', 'evidence']);

interface GoalReport {
  reason: string;
  evidence: string[];
}

/** The report in the block's JSON, or undefined for anything else. */
function reportOf(payload: string): GoalReport | undefined {
  let value: unknown;
  try {
    value = JSON.parse(payload);
  } catch {
    return undefined;
  }
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return undefined;
  const { version, outcome, reason, evidence = null } = value as Record<string, unknown>;
  if (Object.keys(value).some((key) => !FIELDS.has(key)) || version !== 1) return undefined;
  if (outcome !== 'complete' && outcome !== 'needs_input') return undefined;
  if (typeof reason !== 'string' || !reason.trim()) return undefined;
  const items: unknown = evidence ?? [];
  if (!Array.isArray(items) || !items.every((item) => typeof item === 'string')) return undefined;
  return { reason: reason.trim(), evidence: items };
}

/** Where a fence that may still become the report's begins at the end of `text`, or its length. */
function fenceBegun(text: string): number {
  const at = Math.max(text.lastIndexOf('\n') + 1, text.lastIndexOf('```'));
  return FENCE.startsWith(text.slice(at)) ? at : text.length;
}

/**
 * `text` without the report it ends with. While it is being `written`, whatever has arrived of the
 * block is left out too. Once it is whole, a block the platform would not take for a report stays.
 */
function splitReport(text: string, written: boolean): { text: string; report?: GoalReport } {
  const start = text.indexOf(FENCE);
  if (start === -1) return { text: written ? text.slice(0, fenceBegun(text)) : text };
  const [opening] = text.slice(start).split('\n', 1);
  if (opening.trimEnd() !== FENCE) return { text };
  if (written) return { text: text.slice(0, start) };
  const body = text.slice(start + opening.length + 1);
  // Three backticks inside a JSON string do not end the block.
  const close = body.search(/```[^\S\n]*(?:\n|$)/);
  if (close === -1 || body.slice(close + 3).trim()) return { text };
  const report = reportOf(body.slice(0, close));
  return report ? { text: text.slice(0, start).trimEnd(), report } : { text };
}

/**
 * The words of a round's final message, and the report it ended with. A message that is nothing
 * but the report reads as the reason the agent gave in it. What the platform refused as a report
 * stays as the agent wrote it.
 */
export function goalReply(
  text: string,
  { reportParse }: GoalTurn,
  written = false,
): { text: string; report?: GoalReport } {
  if (reportParse && reportParse !== 'valid') return { text };
  const reply = splitReport(text, written);
  return reply.report && !reply.text ? { ...reply, text: reply.report.reason } : reply;
}

interface RoundRows {
  events: AgentEvent[];
  messages: AgentThreadMessage[];
  goalTurn?: GoalTurn;
}

/**
 * A turn's rows as Chat shows them. In an automatic goal round, its final message loses the report,
 * which goes to the round's note. Every other turn's rows are returned as they are.
 */
export function goalRoundRows(turn: RoundRows): RoundRows {
  const { goalTurn } = turn;
  if (!goalTurn) return turn;
  const logged = loggedReply(turn.events, goalTurn);
  const stored = storedReply(turn.messages, goalTurn);
  const rows = { events: logged.rows, messages: stored.rows };
  const report = logged.report ?? stored.report;
  if (!report) return { ...rows, goalTurn };
  // The job records no evidence, and nothing of what a stopped round reported.
  const reportDetail = goalTurn.reportDetail ?? report.reason;
  return { ...rows, goalTurn: { ...goalTurn, reportDetail, evidence: report.evidence } };
}

function replaced<T>(rows: readonly T[], index: number, ...by: T[]): T[] {
  return [...rows.slice(0, index), ...by, ...rows.slice(index + 1)];
}

function loggedReply(rows: AgentEvent[], goalTurn: GoalTurn) {
  const last = rows.findLastIndex((row) => row.kind === 'message');
  const event = rows[last];
  if (event?.kind !== 'message') return { rows };
  const { text, report } = goalReply(event.text, goalTurn, event.streaming);
  if (text === event.text) return { rows };
  // An answer that so far is nothing but the report has no row yet.
  const shown = text.trim() ? [{ ...event, text }] : [];
  return { rows: replaced(rows, last, ...shown), report };
}

function storedReply(rows: AgentThreadMessage[], goalTurn: GoalTurn) {
  const last = rows.findLastIndex((row) => row.role === 'assistant');
  const message = rows[last];
  if (!message) return { rows };
  // The rest of a long message is read on request (`ThreadTurn`), and the report is at its end.
  if (message.contentTruncated) return { rows: replaced(rows, last, { ...message, goalTurn }) };
  const { text, report } = goalReply(message.content, goalTurn);
  if (!report) return { rows };
  return { rows: replaced(rows, last, { ...message, content: text }), report };
}
