// A call by which the agent asks the owner: its questions, and what the record says was answered.

import { asRecord } from '@/lib/record';
import { asParsedRecord, firstText } from '../../trajectory/payload';
import type { ToolUseEvent } from '../../types';
import { toolKey } from '../toolActivity';

export interface AskedQuestion {
  question: string;
  options: { label: string; description?: string }[];
  /** As recorded: an option's label, several of them, or the owner's own words. */
  answer?: string;
}

/** Claude Code's tool, and OpenCode's and Kilo's. */
const QUESTION_TOOLS = new Set(['askuserquestion', 'question']);

function answerTo(question: string, event: ToolUseEvent): string | undefined {
  if (event.resultState !== undefined && event.resultState !== 'received') return undefined;
  const recorded = asRecord(asRecord(event.structuredOutput).answers)[question];
  if (typeof recorded === 'string') return firstText(recorded);
  const output = event.output?.join('\n') ?? '';
  const start = `"${question}"="`;
  const from = output.indexOf(start);
  if (from < 0) return undefined;
  const rest = output.slice(from + start.length);
  // The next answer or the end of the sentence follows the closing quote.
  const end = rest.search(/"(?:, "|\. |\.?$)/);
  return end < 0 ? undefined : firstText(rest.slice(0, end));
}

function readQuestion(entry: Record<string, unknown>, event: ToolUseEvent): AskedQuestion | null {
  const question = firstText(entry.question);
  if (!question) return null;
  const offered = Array.isArray(entry.options) ? entry.options.map(asRecord) : [];
  const options = offered.flatMap((option) => {
    const label = firstText(option.label);
    return label ? [{ label, description: firstText(option.description) }] : [];
  });
  return { question, options, answer: answerTo(question, event) };
}

/** Null for any other call, and for one whose questions are not recorded as such. */
export function askedQuestions(event: ToolUseEvent): AskedQuestion[] | null {
  if (event.nativeKind || event.mcpServer || !QUESTION_TOOLS.has(toolKey(event.tool))) return null;
  const { questions } = asParsedRecord(event.input);
  if (!Array.isArray(questions) || questions.length === 0) return null;
  const asked = questions.map((entry) => readQuestion(asRecord(entry), event));
  return asked.every((entry) => entry !== null) ? asked : null;
}
