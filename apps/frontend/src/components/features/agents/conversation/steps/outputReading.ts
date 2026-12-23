// The one line of a call's recorded output that says how the call came out.

import type { Translator } from '@/lib/i18n/translate';
import { EMPTY_TOOL_OUTPUT } from '../../adapt/events';
import { asRecord } from '@/lib/record';
import { parseJsonText } from '../../trajectory/payload';
import { withoutErrorTag } from '../../trajectory/taskStepText';
import type { ToolUseEvent } from '../../types';
import { latestOutputLines } from '../latestOutputLines';
import { isStopNotice } from '../stopNotice';
import { withoutExitLine } from '../toolCallReading';

export interface CallOutput {
  /** What the call returned, without what its runtime wrapped it in or added to it. */
  text: string;
  /** Its lines as a terminal shows them. */
  lines: string[];
  /** False when the record holds only a part, whose last line is not the output's last. */
  whole: boolean;
  /** The runtime's own error message, not something the call printed. */
  runtimeError: boolean;
}

/** The host keeps this many characters of most runtimes' results and does not mark the cut. */
const HOST_OUTPUT_CHARS = 4000;
/** No row shows more of a line, and a minified file is one line. */
const LINE_CHARS = 1000;

const PLATFORM_NOTICE = /\n\n\[Content truncated: [^\]\n]*\]$/;
const REMINDER = /<system-reminder>[\s\S]*?<\/system-reminder>/g;
/** Claude Code stores a long output in a file and returns the file's path and its first lines. */
const STORED_OUTPUT = /^\s*<persisted-output>/;
const CONTENT_BLOCKS = /^\s*(?:\[\s*\{\s*"type"|\{\s*"content"\s*:\s*\[)/;

function hostCut(text: string): boolean {
  // The host counts code points, of which a string has at most `length` and at least half of it.
  return (
    text.length >= HOST_OUTPUT_CHARS &&
    text.length <= HOST_OUTPUT_CHARS * 2 &&
    Array.from(text).length === HOST_OUTPUT_CHARS
  );
}

const BLOCK_TYPES = new Set(['text', 'image', 'audio', 'resource', 'resource_link']);

/** The start of the first text block, as far as it goes. */
const FIRST_BLOCK_TEXT =
  /^\s*(?:\{\s*"content"\s*:\s*)?\[\s*\{\s*"type"\s*:\s*"text"\s*,\s*"text"\s*:\s*"((?:[^"\\]+|\\[\s\S])*)/;

/** What is left of a text block the cut fell in. */
function cutBlockText(text: string): string | undefined {
  const body = FIRST_BLOCK_TEXT.exec(text)?.[1];
  if (body === undefined) return undefined;
  // The cut may fall inside a character's escape.
  const kept = parseJsonText(`"${body}"`) ?? parseJsonText(`"${body.replace(/\\u\w{0,3}$/, '')}"`);
  return typeof kept === 'string' ? kept : undefined;
}

/**
 * pi and MCP results are recorded as JSON content blocks. Undefined when a cut left no text of
 * them.
 */
function withoutBlocks(text: string, cut: boolean): string | undefined {
  if (!CONTENT_BLOCKS.test(text)) return text;
  const parsed = parseJsonText(text);
  if (parsed === undefined) return cut ? cutBlockText(text) : text;
  const recorded = Array.isArray(parsed) ? parsed : asRecord(parsed).content;
  const blocks = Array.isArray(recorded) ? recorded.map(asRecord) : [];
  if (!blocks.every(({ type }) => BLOCK_TYPES.has(String(type)))) return text;
  return blocks.flatMap((block) => (typeof block.text === 'string' ? [block.text] : [])).join('\n');
}

/** Null when no output of the call's own is recorded, a stopped call's notice included. */
export function callOutput(event: ToolUseEvent): CallOutput | null {
  if (!event.output || isStopNotice(event.resultState, event.outputIsError)) return null;
  const recorded = event.output.join('\n');
  if (recorded === EMPTY_TOOL_OUTPUT) return null;
  const cut = event.outputTruncated === true || hostCut(recorded);
  const inner = withoutBlocks(recorded.replace(PLATFORM_NOTICE, ''), cut);
  const readable = inner !== undefined && !STORED_OUTPUT.test(inner);
  const said = readable ? inner.replace(REMINDER, '') : '';
  const untagged = withoutErrorTag(said);
  const runtimeError = untagged !== said.trim();
  const text = withoutExitLine(runtimeError ? untagged : said, event.outputIsError);
  return {
    text,
    lines: latestOutputLines(text, Infinity).map((line) => line.slice(0, LINE_CHARS)),
    whole: readable && !cut,
    runtimeError,
  };
}

/** Lines a runtime prints about itself or when there is nothing to say, and a lone tag. */
const SILENT =
  /^\s*\((?:(?:bash|command) completed with )?no output\)\s*$|^Shell cwd was reset to |^\s*<\/?[\w-]+>\s*$/i;
/** Lines that say only that something ended, and with which code. */
const ENDING =
  /^\s*(?:(?:command |process )?exited with (?:exit )?(?:code|status) \d+|exit(?:[ _-]?(?:code|status))?\s*[=:]?\s*-?\d+|make(?:\[\d+\])?: \*\*\* \[.*\] Error \d+)\.?\s*$/i;

function speaks(line: string): boolean {
  return /[\p{L}\p{N}]/u.test(line) && !SILENT.test(line);
}

function telling(line: string): boolean {
  return speaks(line) && !ENDING.test(line);
}

/** The first line of a tool's answer. A JSON answer has none that reads as words. */
export function firstLine(output: Pick<CallOutput, 'text' | 'lines'>): string | undefined {
  if (/^\s*[{[]/.test(output.text)) return undefined;
  return output.lines.find(telling)?.replace(/^#{1,6}\s+/, '');
}

interface TestSummary {
  text: string;
  /** Tests failed, or none ran. */
  bad: boolean;
}

const PYTEST =
  /^=*\s*((?:\d+ (?:failed|passed|skipped|deselected|xfailed|xpassed|rerun|warnings?|errors?)(?:, )?)+|no tests ran) in [\d.]+m?s(?: \([\d:]+\))?\s*=*$/;
const VITEST = /^\s*Tests\s+(\d+ [a-z]+(?: \| \d+ [a-z]+)*) \(\d+\)\s*$/;
const JEST = /^Tests:\s+(\d+ [a-z]+(?:, \d+ [a-z]+)*), \d+ total\s*$/;
const CARGO = /^test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed;/;
const GO_PACKAGE = /^(?:ok|FAIL)\s+\S+\s+(?:[\d.]+s|\(cached\)|\[[^\]]+\])/;

/** Where the tool itself left out a part of what the command printed. */
const LEFT_OUT =
  /^\W*(?:output|\d[\d,]* (?:lines?|characters|chars|bytes|tokens)) truncated\b|^\[Showing (?:lines|last) /i;

function isTotal(line: string): boolean {
  return [PYTEST, VITEST, JEST, CARGO].some((summary) => summary.test(line));
}

function counted(failed: number, passed: number, t: Translator): TestSummary {
  if (failed === 0) return { text: t('step.testsPassed', { count: passed }), bad: false };
  const text =
    passed === 0
      ? t('step.testsFailed', { count: failed })
      : t('step.testsMixed', { failed, passed });
  return { text, bad: true };
}

/** Cargo prints a summary for each test binary, and Go a line for each test. */
function countedTests(lines: string[], t: Translator): TestSummary | undefined {
  const binaries = lines.flatMap((line) => {
    const counts = CARGO.exec(line);
    return counts ? [{ passed: Number(counts[1]), failed: Number(counts[2]) }] : [];
  });
  if (binaries.length > 0) {
    const passed = binaries.reduce((sum, binary) => sum + binary.passed, 0);
    const failed = binaries.reduce((sum, binary) => sum + binary.failed, 0);
    return counted(failed, passed, t);
  }
  if (!lines.some((line) => GO_PACKAGE.test(line))) return undefined;
  const failed = lines.filter((line) => line.startsWith('--- FAIL: ')).length;
  const passed = lines.filter((line) => line.startsWith('--- PASS: ')).length;
  return failed + passed > 0 ? counted(failed, passed, t) : undefined;
}

/** The last line in which pytest, Vitest or Jest states a run's own total. */
function statedTotal(lines: string[]): TestSummary | undefined {
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index];
    const found = PYTEST.exec(line) ?? VITEST.exec(line) ?? JEST.exec(line);
    if (found) {
      const text = found[1].replaceAll(' | ', ', ');
      return { text, bad: /\b(?:failed|errors?)\b|^no tests/.test(text) };
    }
  }
  return undefined;
}

/**
 * How the tests a command ran came out. The host keeps the start of an output it cuts, so what is
 * left may miss a later total: none is given for it.
 */
function testSummary({ lines, whole }: CallOutput, t: Translator): TestSummary | undefined {
  if (!whole) return undefined;
  const gap = lines.findLastIndex((line) => LEFT_OUT.test(line));
  return statedTotal(lines.slice(gap + 1)) ?? (gap < 0 ? countedTests(lines, t) : undefined);
}

/** The last line of the whole output that says something, but never a part as the total. */
export function lastLine({ lines, whole }: CallOutput): string | undefined {
  if (!whole) return undefined;
  const last = lines.findLast(telling) ?? lines.findLast(speaks);
  return last && !isTotal(last) && !LEFT_OUT.test(last) ? last : undefined;
}

/** How a command that did not fail came out. */
export function commandLine(output: CallOutput, t: Translator): string | undefined {
  return testSummary(output, t)?.text ?? lastLine(output);
}

/** Advice printed beside an error, never the error. */
const ADVICE = /^\s*(?:hint|note|help|tip):/i;

/**
 * Lines that give a reason, the surest kind first. A tool states its first error before the ones
 * that follow from it; a traceback and a shell end with theirs.
 */
const REASONS: { pattern: RegExp; last?: boolean }[] = [
  { pattern: /^\s*(?:\S+: ){0,3}(?:fatal|error|fatal error|panic|blocked)(?:\[\w+\])?: \S/i },
  { pattern: /^Command timed out after / },
  { pattern: /^(?:\w+\.)*[A-Z]\w*(?:Error|Exception|Interrupt)(?::|$)/, last: true },
  { pattern: /\berror [A-Z]+\d+: / },
  { pattern: /^npm (?:error|ERR!) (?!code |errno |syscall |path |A complete log)\S/ },
  // Such as pytest's coverage check, after which its summary still says that every test passed.
  { pattern: /^\s*(?:FAIL|FAILED|ERROR|FATAL)\b:?\s+\S/ },
  {
    pattern:
      /(?:no such file or directory|not found|permission denied|no module named \S+|(?:is|not) a directory|connection refused|timed out)\.?\s*$/i,
    last: true,
  },
  {
    pattern:
      /^(?!.*\b(?:0|no) (?:errors?|failures?|failed)\b).*\b(?:errors?|failed|failures?|cannot|can't|could not|unable to|denied|refused|not found|invalid|missing)\b/i,
    last: true,
  },
];

/** Why a command failed, or undefined when its output does not say. */
export function commandFailure(output: CallOutput, t: Translator): string | undefined {
  if (output.runtimeError) return firstLine(output);
  const tests = testSummary(output, t);
  if (tests?.bad) return tests.text;
  // A total that shows no failure, or that a cut output cannot prove, is no reason.
  const lines = output.lines.filter(
    (line) => telling(line) && !ADVICE.test(line) && !isTotal(line) && !LEFT_OUT.test(line),
  );
  for (const { pattern, last } of REASONS) {
    const matches = (line: string) => pattern.test(line);
    const reason = last ? lines.findLast(matches) : lines.find(matches);
    if (reason) return reason;
  }
  return output.whole ? lines.at(-1) : undefined;
}

/** The start of a long output Claude Code stored in a file, with its own words about where. */
export function storedOutputNote(event: ToolUseEvent): string | undefined {
  const recorded = event.output?.join('\n') ?? '';
  if (!STORED_OUTPUT.test(recorded)) return undefined;
  return recorded
    .replace(PLATFORM_NOTICE, '')
    .replace(STORED_OUTPUT, '')
    .replace(/<\/persisted-output>\s*$/, '')
    .trim();
}

const STATED_EXIT = /^Command exited with code (\d+)$/;

/** The code pi writes after the output of a command that failed. */
export function statedExitCode(output: CallOutput): number | null {
  const stated = STATED_EXIT.exec(output.lines.at(-1) ?? '');
  return stated ? Number(stated[1]) : null;
}
