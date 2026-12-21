// What a common tool call asked for, read from its recorded name and
// arguments: the command a shell call ran, the file and lines a read covered,
// and the change a write or an edit asked for. The views draw these instead of
// the arguments written out as JSON. Any other call reads as null and keeps
// its generic rendering.
//
// The tools are those of the agent CLIs this app runs: Claude Code (`Bash`,
// `Read`, `Write`, `Edit`, `MultiEdit`), Codex (`commandExecution`, which the
// transcript names Shell, and the older `shell` and `exec_command`), OpenCode
// and Kilo (`bash`, `read`, `write`, `edit`), pi (`bash`, `read`, `write`,
// `edit`), and an ACP agent, whose call is named by a title and says its kind
// (`execute`, `read`, `edit`) beside it. Nothing here says how a call ended: a
// reading is what the call asked for, never what it did.

import type { Translator } from '@/lib/i18n/translate';

import type { DiffLine } from '../types';

export type ToolCallReading =
  | { kind: 'command'; command: string; description?: string }
  | { kind: 'read'; path: string; lines?: LineRange }
  | {
      kind: 'change';
      path: string;
      /** Each replacement the call asked for; a write is one from nothing. */
      edits: TextEdit[];
      /** A write replaces the whole file, whose earlier lines no record holds. */
      write: boolean;
    };

/** One replacement a change asked for. */
export interface TextEdit {
  before: string;
  after: string;
}

/** The lines a read asked for, numbered from 1; no end means to the end of what it read. */
export interface LineRange {
  start: number;
  end?: number;
}

/** What the views need of a call to read it. */
export interface RecordedCall {
  tool: string;
  input?: unknown;
  /** The MCP server a call went to: such a tool is the server's, whatever its name. */
  mcpServer?: string;
  /** The kind an ACP agent records beside the call's title. */
  nativeKind?: string;
}

const COMMAND_TOOLS = new Set([
  'bash',
  'shell',
  'exec_command',
  'shell_command',
  'execute_command',
  'run_command',
  'commandexecution',
]);
/** Read tools whose `offset` counts lines from 1, as each of these CLIs documents. */
const NUMBERED_READ_TOOLS = new Set(['read']);
const READ_TOOLS = new Set(['read', 'read_file', 'readfile']);
const WRITE_TOOLS = new Set(['write', 'write_file', 'writefile']);
const EDIT_TOOLS = new Set(['edit', 'edit_file', 'editfile', 'multiedit']);

function toolKey(tool: string): string {
  return tool.split(/\.|__/).at(-1)?.toLowerCase() ?? '';
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value);
    } catch {
      return {};
    }
  }
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function text(...values: unknown[]): string | undefined {
  return values.find((value): value is string => typeof value === 'string' && !!value.trim());
}

/** A string as it is, and no other value: an edit of nothing into text is still an edit. */
function rawText(...values: unknown[]): string | undefined {
  return values.find((value): value is string => typeof value === 'string');
}

function lineNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : undefined;
}

/**
 * Tools whose input can be the command line itself: Codex records a command
 * item's command that way, and the transcript names that call Shell.
 */
const COMMAND_LINE_TOOLS = new Set(['commandexecution', 'shell']);

/** One argument as a shell reads it: as it is when plain, single-quoted otherwise. */
function shellWord(word: string): string {
  if (/^[\w@%+=:,./-]+$/.test(word)) return word;
  return `'${word.replaceAll("'", "'\\''")}'`;
}

function commandOf(tool: string, input: unknown): string | undefined {
  const value = record(input);
  const command = value.command ?? value.cmd;
  if (Array.isArray(command) && command.every((part) => typeof part === 'string')) {
    // An argument vector, joined as a command line that runs the same words.
    return text(command.map(shellWord).join(' '));
  }
  if (command !== undefined) return text(command);
  return typeof input === 'string' && COMMAND_LINE_TOOLS.has(tool) ? text(input) : undefined;
}

function pathOf(input: Record<string, unknown>): string | undefined {
  return text(input.file_path, input.filePath, input.path, input.absolute_path);
}

/**
 * The lines a read asked for. Claude Code, OpenCode, Kilo and pi all take
 * `offset` as the first line, counted from 1 (0 reads from the start), and
 * `limit` as the most lines to read.
 */
function rangeOf(input: Record<string, unknown>): LineRange | undefined {
  const offset = lineNumber(input.offset);
  const limit = lineNumber(input.limit);
  if (offset === undefined && limit === undefined) return undefined;
  const start = Math.max(offset ?? 1, 1);
  return limit === undefined || limit === 0 ? { start } : { start, end: start + limit - 1 };
}

function editOf(value: unknown): TextEdit | undefined {
  const edit = record(value);
  const before = rawText(edit.old_string, edit.oldString, edit.oldText, edit.old_str);
  const after = rawText(edit.new_string, edit.newString, edit.newText, edit.new_str);
  return before === undefined || after === undefined ? undefined : { before, after };
}

function editsOf(input: Record<string, unknown>): TextEdit[] {
  if (Array.isArray(input.edits)) return input.edits.flatMap((edit) => editOf(edit) ?? []);
  const edit = editOf(input);
  return edit ? [edit] : [];
}

type CallKind = 'command' | 'read' | 'write' | 'edit';

/**
 * The kinds an ACP agent records that are read here. An edit that carries a
 * whole file is read as a write.
 */
const NATIVE_KINDS = new Map<string, CallKind>([
  ['execute', 'command'],
  ['read', 'read'],
  ['edit', 'edit'],
]);

function kindOf(key: string): CallKind | null {
  if (COMMAND_TOOLS.has(key)) return 'command';
  if (READ_TOOLS.has(key)) return 'read';
  if (WRITE_TOOLS.has(key)) return 'write';
  if (EDIT_TOOLS.has(key)) return 'edit';
  return null;
}

function readCommand(key: string, input: unknown): ToolCallReading | null {
  const command = commandOf(key, input);
  if (!command) return null;
  const description = text(record(input).description);
  return { kind: 'command', command, ...(description ? { description } : {}) };
}

function readFile(
  key: string,
  kind: 'read' | 'write' | 'edit',
  input: unknown,
): ToolCallReading | null {
  const value = record(input);
  const path = pathOf(value);
  if (!path) return null;
  if (kind === 'read') {
    const lines = NUMBERED_READ_TOOLS.has(key) ? rangeOf(value) : undefined;
    return { kind: 'read' as const, path, ...(lines ? { lines } : {}) };
  }
  const edits = editsOf(value);
  // An ACP edit that carries a whole file, as a write does, is read as one.
  const content = rawText(value.content);
  if (kind === 'write' || edits.length === 0) {
    return content === undefined
      ? null
      : { kind: 'change' as const, path, edits: [{ before: '', after: content }], write: true };
  }
  return { kind: 'change' as const, path, edits, write: false };
}

function readCall({ tool, input, mcpServer, nativeKind }: RecordedCall): ToolCallReading | null {
  if (tool.startsWith('mcp__') || mcpServer) return null;
  // An ACP agent's call is named by a free-text title, so the kind it records
  // decides, and nothing is read from the title.
  const key = nativeKind ? '' : toolKey(tool);
  const kind = nativeKind ? (NATIVE_KINDS.get(nativeKind) ?? null) : kindOf(key);
  if (kind === 'command') return readCommand(key, input);
  return kind === null ? null : readFile(key, kind, input);
}

// A recorded call's arguments never change, and a long trajectory draws its
// rows again for every streamed event, so each call is read once: by its
// arguments when they are an object, and by the call's own record when they
// are text, which a search would otherwise parse again at every keystroke.
const readings = new WeakMap<
  object,
  { name: string; input: unknown; reading: ToolCallReading | null }
>();

/** Read a call's recorded arguments as the call they describe, or null for any other call. */
export function readToolCall(call: RecordedCall): ToolCallReading | null {
  const { input } = call;
  const key = input && typeof input === 'object' ? input : call;
  const name = [call.tool, call.mcpServer ?? '', call.nativeKind ?? ''].join('\u0000');
  const known = readings.get(key);
  if (known?.name === name && known.input === input) return known.reading;
  const reading = readCall(call);
  readings.set(key, { name, input, reading });
  return reading;
}

/** A text's lines, without the empty one after a final line break. */
export function linesOf(value: string): string[] {
  if (value === '') return [];
  const lines = value.split('\n');
  if (lines.at(-1) === '') lines.pop();
  return lines;
}

/** Above this many pairs of lines, an edit is drawn as removed then added, without matching. */
const MATCHED_LINE_PAIRS = 250_000;

/**
 * The lines an edit keeps, removes and adds, matched as the longest run of
 * lines common to both sides, so lines an edit repeats only to locate itself
 * read as kept rather than as removed and added again.
 */
export function lineDiff(before: string, after: string): DiffLine[] {
  const old = linesOf(before);
  const next = linesOf(after);
  if (old.length * next.length > MATCHED_LINE_PAIRS) {
    return [
      ...old.map((line) => ({ marker: 'del' as const, text: line })),
      ...next.map((line) => ({ marker: 'add' as const, text: line })),
    ];
  }
  // common[i][j]: how many lines old[i..] and next[j..] share, in order.
  const common = Array.from({ length: old.length + 1 }, () =>
    new Array<number>(next.length + 1).fill(0),
  );
  for (let i = old.length - 1; i >= 0; i -= 1) {
    for (let j = next.length - 1; j >= 0; j -= 1) {
      common[i][j] =
        old[i] === next[j]
          ? common[i + 1][j + 1] + 1
          : Math.max(common[i + 1][j], common[i][j + 1]);
    }
  }
  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < old.length || j < next.length) {
    if (i < old.length && j < next.length && old[i] === next[j]) {
      lines.push({ marker: 'ctx', text: old[i] });
      i += 1;
      j += 1;
    } else if (i < old.length && (j === next.length || common[i + 1][j] >= common[i][j + 1])) {
      lines.push({ marker: 'del', text: old[i] });
      i += 1;
    } else {
      lines.push({ marker: 'add', text: next[j] });
      j += 1;
    }
  }
  return lines;
}

/** A change's lines: each edit's diff, a `hunk` line between two edits. */
export interface ChangeDiff {
  lines: DiffLine[];
  added: number;
  removed: number;
}

// Matched once per change: `readToolCall` hands the same edits back for the same call.
const diffs = new WeakMap<TextEdit[], ChangeDiff>();

export function changeDiff(reading: Extract<ToolCallReading, { kind: 'change' }>): ChangeDiff {
  const known = diffs.get(reading.edits);
  if (known) return known;
  const lines = reading.edits.flatMap((edit, index) => [
    ...(index > 0 ? [{ marker: 'hunk' as const, text: '' }] : []),
    ...lineDiff(edit.before, edit.after),
  ]);
  const diff = {
    lines,
    added: lines.filter((line) => line.marker === 'add').length,
    removed: lines.filter((line) => line.marker === 'del').length,
  };
  diffs.set(reading.edits, diff);
  return diff;
}

const CLAUDE_EXIT_LINE = /^Exit code (\d+)(?:\n|$)/;

/**
 * The exit code a command's records state: the runtime's own field (Codex),
 * or the line Claude Code writes first in a failed command's result. A
 * result that states none, as Claude Code's successful ones, has none.
 */
export function recordedExitCode(
  exitCode: number | null | undefined,
  output: string | undefined,
  isError: boolean | undefined,
): number | null {
  if (typeof exitCode === 'number') return exitCode;
  const stated = isError && output ? CLAUDE_EXIT_LINE.exec(output) : null;
  return stated ? Number(stated[1]) : null;
}

/**
 * A command's output without the "Exit code N" line Claude Code starts a failed
 * result with, which the call's exit code badge already shows.
 */
export function withoutExitLine(output: string, isError: boolean | undefined): string {
  return isError ? output.replace(CLAUDE_EXIT_LINE, '') : output;
}

/** What a command wrote to stderr, when its runtime recorded the stream apart (Claude Code). */
export function recordedStderr(structuredOutput: unknown): string | undefined {
  const value = record(structuredOutput);
  return typeof value.stderr === 'string' && value.stderr.trim() ? value.stderr : undefined;
}

/** The last `count` lines of a text, and how many lines it has in all. */
export function lastLines(value: string, count: number): { lines: string[]; total: number } {
  const lines = linesOf(value.replace(/\s+$/, ''));
  return { lines: lines.slice(-count), total: lines.length };
}

/** The lines a read asked for, in words. */
export function lineRangeText(t: Translator, lines: LineRange): string {
  return lines.end === undefined
    ? t('toolCall.fromLine', { start: lines.start })
    : t('toolCall.lines', { start: lines.start, end: lines.end });
}

/** A call's one-line reading, as a search finds it: what its row shows, in the same words. */
export function toolCallRowText(t: Translator, reading: ToolCallReading): string {
  if (reading.kind === 'command') {
    return [reading.description, `$ ${reading.command}`].filter(Boolean).join(' ');
  }
  if (reading.kind === 'read') {
    return reading.lines ? `${reading.path} ${lineRangeText(t, reading.lines)}` : reading.path;
  }
  const { added, removed } = changeDiff(reading);
  return reading.write ? `${reading.path} +${added}` : `${reading.path} +${added} −${removed}`;
}
