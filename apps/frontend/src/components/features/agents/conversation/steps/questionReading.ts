// A call by which the agent asks the owner: its questions, and what the record says was answered.

import { asRecord } from '@/lib/record';
import { asParsedRecord, firstText } from '../../trajectory/payload';
import type { ToolUseEvent } from '../../types';
import { toolKey } from '../toolActivity';

export interface AskedQuestion {
  question: string;
  options: { label: string; description?: string; chosen: boolean }[];
  /** As recorded: an option's label, several of them, or the owner's own words. */
  answer?: string;
  /** The answer says something other than the options it was given. */
  written: boolean;
}

/** Claude Code's tool, and OpenCode's and Kilo's. */
const QUESTION_TOOLS = new Set(['askuserquestion', 'question']);

/** The host passes on no more questions in one call. */
const MAX_QUESTIONS = 10;

/** What follows the last answer in the sentence that records them. */
const CLOSING = '". You can now ';

/** The answer in `"question"="answer"`, which may itself have quotes and full stops in it. */
function writtenAnswer(
  output: string,
  question: string,
  asked: readonly string[],
): string | undefined {
  const start = `"${question}"="`;
  const from = output.indexOf(start);
  if (from < 0) return undefined;
  const rest = output.slice(from + start.length);
  const next = asked.map((other) => rest.indexOf(`", "${other}"="`)).filter((at) => at >= 0);
  if (next.length) return rest.slice(0, Math.min(...next));
  const closing = rest.lastIndexOf(CLOSING);
  if (closing >= 0) return rest.slice(0, closing);
  return /^([^]*)"\.?\s*$/.exec(rest)?.[1];
}

/**
 * How many characters of labels are compared to read one call. Only labels that begin with one
 * another need many.
 */
const MAX_COMPARED = 1_000_000;

/**
 * The options `answer` names, each in full and joined by commas, which a label may have in it too.
 * Null when it says anything else, or when `compared` runs out before that is known.
 */
function namedOptions(
  answer: string,
  labels: readonly string[],
  compared: { left: number },
): string[] | null {
  compared.left -= labels.reduce((sum, { length }) => sum + length, 0);
  for (const label of labels) {
    if (compared.left < 0) return null;
    if (answer === label) return [label];
    if (!answer.startsWith(`${label}, `)) continue;
    const others = labels.filter((other) => other !== label);
    const rest = namedOptions(answer.slice(label.length + 2), others, compared);
    if (rest) return [label, ...rest];
  }
  return null;
}

function answerTo(
  question: string,
  asked: readonly string[],
  event: ToolUseEvent,
): string | undefined {
  if (event.resultState !== undefined && event.resultState !== 'received') return undefined;
  const recorded = asRecord(asRecord(event.structuredOutput).answers)[question];
  if (typeof recorded === 'string') return firstText(recorded);
  return firstText(writtenAnswer(event.output?.join('\n') ?? '', question, asked));
}

function readQuestion(
  entry: Record<string, unknown>,
  asked: readonly string[],
  event: ToolUseEvent,
  compared: { left: number },
): AskedQuestion | null {
  const question = firstText(entry.question);
  if (!question) return null;
  const offered = Array.isArray(entry.options) ? entry.options.map(asRecord) : [];
  const options = offered.flatMap((option) => {
    const label = firstText(option.label);
    return label ? [{ label, description: firstText(option.description) }] : [];
  });
  const answer = answerTo(question, asked, event);
  const labels = [...new Set(options.map(({ label }) => label))];
  // Claude Code's field, and OpenCode's and Kilo's.
  const several = entry.multiSelect === true || entry.multiple === true;
  const named = several
    ? namedOptions(answer ?? '', labels, compared)
    : labels.filter((l) => l === answer);
  return {
    question,
    options: options.map((option) => ({ ...option, chosen: !!named?.includes(option.label) })),
    answer,
    written: answer !== undefined && !named?.length,
  };
}

/** Null for any other call, and for one whose questions are not recorded as such. */
export function askedQuestions(event: ToolUseEvent): AskedQuestion[] | null {
  if (event.nativeKind || event.mcpServer || !QUESTION_TOOLS.has(toolKey(event.tool))) return null;
  const { questions } = asParsedRecord(event.input);
  if (!Array.isArray(questions) || questions.length === 0) return null;
  // Each answer ends where any other question begins, so many of them would take long to read.
  if (questions.length > MAX_QUESTIONS) return null;
  const entries = questions.map(asRecord);
  const asked = entries.flatMap(({ question }) => firstText(question) ?? []);
  const compared = { left: MAX_COMPARED };
  const read = entries.map((entry) => readQuestion(entry, asked, event, compared));
  return read.every((entry) => entry !== null) ? read : null;
}
