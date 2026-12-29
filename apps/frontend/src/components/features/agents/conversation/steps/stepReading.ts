// A call as its row says it: what it did in plain words, and how that came out.

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { asRecord } from '@/lib/record';
import { backgroundTaskId } from '../../adapt/backgroundCommands';
import { asParsedRecord, firstText } from '../../trajectory/payload';
import type { ToolUseEvent } from '../../types';
import { parseToolActivity, recordedDelegationReply, toolKey } from '../toolActivity';
import { activityTitle } from '../ToolActivityDetails';
import { callFailed, toolResultLabel } from '../callOutcome';
import {
  callKindOf,
  changeDiff,
  linesOf,
  readToolCall,
  recordedExitCode,
  type ToolCallReading,
} from '../toolCallReading';
import { shellCommand, toolKind, toolSummary, type ToolKind } from '../toolSummary';
import {
  callOutput,
  commandFailure,
  commandLine,
  firstLine,
  lastLine,
  statedExitCode,
  type CallOutput,
} from './outputReading';
import { askedQuestions, type AskedQuestion } from './questionReading';
import { stepFailed } from './rowOutcome';

export interface StepReading {
  /** What it did: the agent's own description, or words made from the call. */
  title: string;
  /** How it came out, on one line. Absent when nothing recorded says. */
  result?: string;
  /** Only a failed call: a stopped, cancelled or skipped one did nothing wrong. */
  failed: boolean;
  running: boolean;
  icon: ToolKind;
  /** The whole call, for a tooltip and for assistive technology. */
  summary: string;
  durationMs?: number;
}

const TITLE_CHARS = 100;
const RESULT_CHARS = 140;

/** On one line, without the rules a tool draws around a heading. */
function oneLine(value: string, limit: number): string {
  const line = value
    .slice(0, limit * 4)
    .replace(/\s+/g, ' ')
    .replace(/^ ?[=*_#-]{3,} | [=*_#-]{3,} ?$/g, '')
    .trim();
  const letters = Array.from(line);
  if (letters.length <= limit && value.length <= limit * 4) return line;
  return `${letters
    .slice(0, limit - 1)
    .join('')
    .trimEnd()}…`;
}

type FileVerb = 'read' | 'list' | 'create' | 'write' | 'edit' | 'delete';

/** What a call did, as far as its kind decides its words. */
type CallShape =
  | { kind: 'command'; command?: string }
  | { kind: 'file'; verb: FileVerb; path: string }
  | { kind: 'patch'; verb: FileVerb; paths: string[]; added: number; removed: number }
  | { kind: 'question'; questions: AskedQuestion[] }
  | { kind: 'search' | 'web' | 'mcp' | 'delegation' | 'other' };

function pathOf(input: Record<string, unknown>): string | undefined {
  return firstText(
    input.file_path,
    input.filePath,
    input.path,
    input.absolute_path,
    input.notebook_path,
  );
}

const PATCHED_FILE = /^\*\*\* (Add|Update|Delete) File: (.+)$/gm;
const PATCH_VERBS = { Add: 'create', Update: 'edit', Delete: 'delete' } as const;

/** The patch OpenCode and Kilo give a GPT model in place of their edit tool. */
function patchShape(input: Record<string, unknown>): CallShape | undefined {
  const patch = firstText(input.patchText, input.patch, input.input);
  const files = patch ? [...patch.matchAll(PATCHED_FILE)] : [];
  if (!patch || files.length === 0) return undefined;
  const verbs = new Set(files.map(([, action]) => PATCH_VERBS[action as keyof typeof PATCH_VERBS]));
  const lines = patch.split('\n');
  return {
    kind: 'patch',
    verb: verbs.size === 1 ? [...verbs][0] : 'edit',
    paths: files.map(([, , path]) => path.trim()),
    added: lines.filter((line) => line.startsWith('+')).length,
    removed: lines.filter((line) => line.startsWith('-')).length,
  };
}

interface ChangedFile {
  path: string;
  verb: FileVerb;
  added: number;
  removed: number;
}

/** One file of a change by Codex, with its diff, or its whole text where it is new or gone. */
function codexChange(change: unknown): ChangedFile | undefined {
  const { path, kind, diff } = asRecord(change);
  if (typeof path !== 'string') return undefined;
  const text = typeof diff === 'string' ? diff : '';
  const { type } = asRecord(kind);
  if (type === 'add') return { path, verb: 'create', added: linesOf(text).length, removed: 0 };
  if (type === 'delete') return { path, verb: 'delete', added: 0, removed: linesOf(text).length };
  // Before its first hunk, a diff's lines with a sign are the names of the file.
  const lines = linesOf(text.slice(Math.max(0, text.search(/^@@/m))));
  const signed = (sign: string) => lines.filter((line) => line.startsWith(sign)).length;
  return { path, verb: 'edit', added: signed('+'), removed: signed('-') };
}

function codexShape({ changes }: Record<string, unknown>): CallShape | undefined {
  const files = (Array.isArray(changes) ? changes : []).flatMap(
    (change) => codexChange(change) ?? [],
  );
  if (files.length === 0) return undefined;
  const verbs = new Set(files.map(({ verb }) => verb));
  return {
    kind: 'patch',
    verb: verbs.size === 1 ? files[0].verb : 'edit',
    paths: files.map(({ path }) => path),
    added: files.reduce((sum, { added }) => sum + added, 0),
    removed: files.reduce((sum, { removed }) => sum + removed, 0),
  };
}

const PATCHES = new Map<string, (input: Record<string, unknown>) => CallShape | undefined>([
  ['apply_patch', patchShape],
  ['patch', patchShape],
  ['filechange', codexShape],
]);

/** Only Claude Code records that a write made the file. */
function madeFile(event: ToolUseEvent): boolean {
  if (event.resultState !== 'received') return false;
  return (
    asRecord(event.structuredOutput).type === 'create' ||
    /^File created successfully at: /.test(event.output?.[0] ?? '')
  );
}

const NATIVE_VERBS = new Map<string, FileVerb>([
  ['read', 'read'],
  ['edit', 'edit'],
  ['delete', 'delete'],
]);

const OTHER_VERBS = new Map<string, FileVerb>([
  ['notebookedit', 'edit'],
  ['ls', 'list'],
  ['list', 'list'],
]);

function fileVerb(event: ToolUseEvent, key: string): FileVerb | undefined {
  if (event.nativeKind) return NATIVE_VERBS.get(event.nativeKind);
  const kind = callKindOf(key);
  if (kind === 'write') return madeFile(event) ? 'create' : 'write';
  if (kind === 'read' || kind === 'edit') return kind;
  return OTHER_VERBS.get(key);
}

function shapeOf(event: ToolUseEvent, reading: ToolCallReading | null, icon: ToolKind): CallShape {
  if (reading?.kind === 'command') return { kind: 'command', command: reading.command };
  if (icon === 'mcp') return { kind: 'mcp' };
  const questions = askedQuestions(event);
  if (questions) return { kind: 'question', questions };
  const input = asParsedRecord(event.input);
  const key = event.nativeKind ? '' : toolKey(event.tool);
  const verb = fileVerb(event, key);
  const path = pathOf(input);
  if (verb && path) return { kind: 'file', verb, path };
  const patchOf = PATCHES.get(key);
  if (patchOf) return patchOf(input) ?? { kind: 'other' };
  if (icon === 'command') return { kind: 'command' };
  if (icon === 'subagent' || icon === 'tasks') return { kind: 'delegation' };
  return { kind: icon === 'search' || icon === 'web' ? icon : 'other' };
}

const NATIVE_ICONS = new Map<string, ToolKind>([
  ['execute', 'command'],
  ['read', 'read'],
  ['edit', 'edit'],
  ['delete', 'edit'],
  ['move', 'edit'],
  ['search', 'search'],
  ['fetch', 'web'],
]);

/** An ACP agent names a call by a free-text title, so the kind it records decides. */
function iconOf(event: ToolUseEvent): ToolKind {
  return event.nativeKind ? (NATIVE_ICONS.get(event.nativeKind) ?? 'other') : toolKind(event);
}

/** A call that makes a whole file is marked by the file, and one that changes a part by a pen. */
function rowIcon(shape: CallShape, icon: ToolKind): ToolKind {
  if (shape.kind === 'question') return 'question';
  const makes = 'verb' in shape && (shape.verb === 'create' || shape.verb === 'write');
  return makes ? 'file' : icon;
}

function fileName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}

/** The first line of a command, without the shell Codex wraps it in. */
function commandStart(command: string): string {
  const shown = shellCommand(command);
  return shown.split('\n').find((line) => line.trim()) ?? shown;
}

/** An ACP agent's title for a command, unless it is only the tool's name or the command again. */
function nativeTitle(event: ToolUseEvent, command: string | undefined): string | undefined {
  if (!event.nativeKind) return undefined;
  const title = event.tool.trim();
  const said = title.replaceAll('`', '');
  return !/\s/.test(said) || said === command?.trim() ? undefined : title;
}

/** The relay every CLI reaches its MCP connections through; its tools are `alias__tool`. */
const MERGED_SERVER = 'session';

/** `server · tool`, however the runtime records the two. */
function mcpTitle({ tool, mcpServer }: ToolUseEvent): string {
  if (mcpServer && mcpServer !== MERGED_SERVER) {
    return `${mcpServer} · ${tool}`;
  }
  const name = tool.replace(/^mcp__/, '').replace(/^session_{1,2}(?=.+?__)/, '');
  const [, server, own] = /^(.+?)__(.+)$/.exec(name) ?? [];
  if (server) return `${server} · ${own}`;
  return mcpServer ? `${mcpServer} · ${name}` : name;
}

function queryTitle(kind: 'search' | 'web', input: Record<string, unknown>, t: Translator) {
  const url = firstText(input.url);
  if (kind === 'web' && url) {
    return t('step.fetch', { url: url.replace(/^https?:\/\/(?:www\.)?/, '').replace(/\/$/, '') });
  }
  const query = firstText(input.query, input.pattern, input.glob);
  if (!query) return undefined;
  return kind === 'web' ? t('step.webSearch', { query }) : t('step.search', { query });
}

const FILE_TITLES = {
  read: 'step.read',
  list: 'step.list',
  create: 'step.create',
  write: 'step.write',
  edit: 'step.edit',
  delete: 'step.delete',
} as const;

function fileTitle(verb: FileVerb, paths: string[], t: Translator): string {
  return t(FILE_TITLES[verb], { file: paths.map(fileName).join(', ') });
}

function commandTitle(event: ToolUseEvent, command: string | undefined, t: Translator): string {
  const { description } = asParsedRecord(event.input);
  const own = firstText(description, nativeTitle(event, command));
  if (own) return own;
  return command ? t('step.run', { command: commandStart(command) }) : toolSummary(event);
}

function delegationTitle(event: ToolUseEvent, t: Translator): string {
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  const description = firstText(asParsedRecord(event.input).description);
  return description ?? (activity ? activityTitle(t, activity.title) : toolSummary(event));
}

function questionTitle(questions: readonly AskedQuestion[], t: Translator): string {
  return questions.length === 1
    ? t('step.ask', { question: questions[0].question })
    : t('step.askSeveral', { count: questions.length });
}

function titleOf(event: ToolUseEvent, shape: CallShape, t: Translator): string {
  if (shape.kind === 'command') return commandTitle(event, shape.command, t);
  if (shape.kind === 'file') return fileTitle(shape.verb, [shape.path], t);
  if (shape.kind === 'patch') return fileTitle(shape.verb, shape.paths, t);
  if (shape.kind === 'mcp') return mcpTitle(event);
  if (shape.kind === 'delegation') return delegationTitle(event, t);
  if (shape.kind === 'question') return questionTitle(shape.questions, t);
  if (event.nativeKind) return event.tool;
  const input = asParsedRecord(event.input);
  const query = shape.kind === 'other' ? undefined : queryTitle(shape.kind, input, t);
  return query ?? firstText(input.description) ?? toolSummary(event);
}

const COUNTS = {
  lines: { one: 'step.lines.one', other: 'step.lines.other' },
  files: { one: 'step.files.one', other: 'step.files.other' },
  edits: { one: 'step.edits.one', other: 'step.edits.other' },
} as const;

function count(value: number, noun: keyof typeof COUNTS, t: Translator): string {
  return t(value === 1 ? COUNTS[noun].one : COUNTS[noun].other, { count: value });
}

function wholeNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : undefined;
}

/** pi's line after a part of a file, saying how to read on. */
const PI_READ_NOTICE = /\n\n\[(?:Showing lines |\d+ more lines )[^\n]*\]$/;
/** How Claude Code, OpenCode and Kilo number the lines of a file. */
const NUMBERED_LINE = /^\s*\d+(?:→|\t|: |:$|\| |\|$)/;

/** How many lines of the file came back, where the runtime's own format tells. */
function readLines(event: ToolUseEvent, output: CallOutput | null): number | undefined {
  const structured = asRecord(event.structuredOutput);
  if (structured.type !== undefined && structured.type !== 'text') return undefined;
  const recorded = wholeNumber(asRecord(structured.file).numLines);
  if (recorded !== undefined) return recorded;
  if (!output?.whole || event.nativeKind) return undefined;
  if (firstText(asParsedRecord(event.input).path)) {
    // pi returns the text of the file as it is.
    const image = output.text.startsWith('Read image file [');
    return image ? undefined : linesOf(output.text.replace(PI_READ_NOTICE, '')).length;
  }
  return output.text.split('\n').filter((line) => NUMBERED_LINE.test(line)).length || undefined;
}

function changedLines(added: number, removed: number): string | undefined {
  if (added === 0 && removed === 0) return undefined;
  if (removed === 0) return `+${added}`;
  return added === 0 ? `−${removed}` : `+${added} −${removed}`;
}

function changeResult(
  reading: ToolCallReading | null,
  shape: CallShape,
  t: Translator,
): string | undefined {
  if (shape.kind === 'patch') return changedLines(shape.added, shape.removed);
  if (reading?.kind !== 'change') return undefined;
  if (!reading.write && reading.edits.every((edit) => edit.before === edit.after)) {
    return t('toolCall.noChange');
  }
  const { added, removed } = changeDiff(reading);
  return reading.write ? `+${added}` : changedLines(added, removed);
}

const FIRST = {
  lines: { one: 'step.firstLines.one', other: 'step.firstLines.other' },
  files: { one: 'step.firstFiles.one', other: 'step.firstFiles.other' },
  results: { one: 'step.firstResults.one', other: 'step.firstResults.other' },
} as const;

function firstOf(value: number, noun: keyof typeof FIRST, t: Translator): string {
  return t(value === 1 ? FIRST[noun].one : FIRST[noun].other, { count: value });
}

/** Whether Claude Code's Grep or Glob returned only the first of what it found. */
function stoppedAtLimit(value: number, found: Record<string, unknown>): boolean {
  const limit = wholeNumber(found.appliedLimit);
  return found.truncated === true || (limit !== undefined && value >= limit);
}

/** The result as text, which OpenCode and Kilo end with a note when they cut it. */
function searchLine(output: CallOutput, t: Translator): string | undefined {
  const line = firstLine(output);
  const [found, value] = /^(?:Found (\d+)|No )/.exec(line ?? '') ?? [];
  if (!found) return undefined;
  const cut = value && /\bresults are truncated\b/i.test(output.text);
  return cut ? firstOf(Number(value), 'results', t) : line;
}

function searchResult(event: ToolUseEvent, output: CallOutput | null, t: Translator) {
  const found = asRecord(event.structuredOutput);
  // A page after the first is neither all that was found nor the start of it.
  if (wholeNumber(found.appliedOffset)) return undefined;
  const lines = found.mode === 'content' ? wholeNumber(found.numLines) : undefined;
  const files = found.mode === 'count' ? undefined : wholeNumber(found.numFiles);
  const value = lines ?? files;
  if (value === undefined) return output ? searchLine(output, t) : undefined;
  const noun = lines === undefined ? 'files' : 'lines';
  return stoppedAtLimit(value, found) ? firstOf(value, noun, t) : count(value, noun, t);
}

function delegationResult(event: ToolUseEvent, output: CallOutput | null, t: Translator) {
  const reply = recordedDelegationReply({
    tool: event.tool,
    input: event.input,
    mcpServer: event.mcpServer,
    resultState: event.resultState,
    output: output?.text,
    structuredOutput: event.structuredOutput,
    outputTruncated: event.outputTruncated,
  });
  if (reply?.state === 'background') return t('step.inBackground');
  return reply?.text ? firstLine({ text: reply.text, lines: linesOf(reply.text) }) : undefined;
}

function readResult(event: ToolUseEvent, output: CallOutput | null, t: Translator) {
  const lines = readLines(event, output);
  return lines === undefined ? undefined : count(lines, 'lines', t);
}

/** The ends the host records for a background command (`BACKGROUND_TASK_END_STATUSES`). */
const BACKGROUND_ENDS = new Map<string | undefined, TranslationKey>([
  ['completed', 'step.backgroundFinished'],
  ['failed', 'step.backgroundFailed'],
  ['stopped', 'step.backgroundStopped'],
  ['killed', 'step.backgroundStopped'],
]);

function backgroundResult({ backgroundEnd }: ToolUseEvent, t: Translator): string {
  return t(BACKGROUND_ENDS.get(backgroundEnd) ?? 'step.inBackground');
}

/** How a call whose result was received came out. */
function receivedResult(
  event: ToolUseEvent,
  shape: CallShape,
  reading: ToolCallReading | null,
  t: Translator,
): string | undefined {
  const output = callOutput(event);
  if (shape.kind === 'command') {
    if (backgroundTaskId(event)) return backgroundResult(event, t);
    return output ? commandLine(output, t) : undefined;
  }
  if (shape.kind === 'file' && shape.verb === 'read') return readResult(event, output, t);
  if (shape.kind === 'file' || shape.kind === 'patch') return changeResult(reading, shape, t);
  if (shape.kind === 'search') return searchResult(event, output, t);
  if (shape.kind === 'delegation') return delegationResult(event, output, t);
  if (shape.kind === 'question') {
    const answers = shape.questions.flatMap(({ answer }) => answer ?? []);
    if (answers.length > 0) return answers.join(', ');
  }
  const line = output ? firstLine(output) : undefined;
  // Claude Code's web search answers with the query again, then its links as JSON.
  return line?.startsWith('Web search results for ') ? undefined : line;
}

/** Why a call failed, or undefined when nothing recorded says. */
function failureReason(event: ToolUseEvent, shape: CallShape, t: Translator): string | undefined {
  const output = callOutput(event);
  if (shape.kind !== 'command') return output ? firstLine(output) : undefined;
  const reason = output ? commandFailure(output, t) : undefined;
  if (reason) return reason;
  const code =
    recordedExitCode(event.exitCode, event.output?.join('\n'), event.outputIsError) ??
    (output ? statedExitCode(output) : null);
  if (code !== null) return t('step.exitCode', { code });
  return output ? lastLine(output) : undefined;
}

function resultOf(
  event: ToolUseEvent,
  shape: CallShape,
  reading: ToolCallReading | null,
  t: Translator,
): string | undefined {
  if (callFailed(event)) return failureReason(event, shape, t) ?? toolResultLabel(event, t);
  if (isRunning(event)) return t('step.running');
  return wasReceived(event) ? receivedResult(event, shape, reading, t) : toolResultLabel(event, t);
}

function isRunning(event: ToolUseEvent): boolean {
  return event.resultState === 'waiting' && !event.stoppedByOwner;
}

/** The cases `toolResultLabel` calls received: any other has words of its own. */
function wasReceived(event: ToolUseEvent): boolean {
  return event.resultState === 'received' && !event.stoppedByOwner;
}

function readCall(event: ToolUseEvent, t: Translator): StepReading {
  const reading = readToolCall(event);
  const icon = iconOf(event);
  const shape = shapeOf(event, reading, icon);
  const result = resultOf(event, shape, reading, t);
  return {
    title: oneLine(titleOf(event, shape, t), TITLE_CHARS),
    ...(result ? { result: oneLine(result, RESULT_CHARS) } : {}),
    failed: stepFailed(event),
    running: isRunning(event),
    icon: rowIcon(shape, icon),
    summary: toolSummary(event),
    ...(event.durationMs === undefined ? {} : { durationMs: event.durationMs }),
  };
}

// An event is replaced when its result arrives and never changed, and `t` is new for each language,
// so a transcript drawn again for a streamed event reads only its new calls.
const readings = new WeakMap<ToolUseEvent, { t: Translator; reading: StepReading }>();

function readOne(event: ToolUseEvent, t: Translator): StepReading {
  const known = readings.get(event);
  if (known?.t === t) return known.reading;
  const reading = readCall(event, t);
  readings.set(event, { t, reading });
  return reading;
}

/** Counts the edits that were made; a failed one is counted beside its reason. */
function editsResult(calls: readonly ToolUseEvent[], t: Translator): string | undefined {
  if (calls.some(isRunning)) return t('step.running');
  const failed = calls.filter(callFailed);
  if (failed.length > 0) {
    const edits = count(calls.length, 'edits', t);
    return t('step.editsFailed', {
      edits,
      failed: failed.length,
      reason: readOne(failed[0], t).result ?? toolResultLabel(failed[0], t),
    });
  }
  const unfinished = calls.filter((event) => !wasReceived(event));
  if (unfinished.length === 0) return count(calls.length, 'edits', t);
  const label = toolResultLabel(unfinished[0], t);
  const made = calls.length - unfinished.length;
  return made === 0 ? label : `${count(made, 'edits', t)} · ${label}`;
}

/** `calls` is one call, or neighbouring edits of one file. */
export function readStep(calls: readonly ToolUseEvent[], t: Translator): StepReading {
  const first = readOne(calls[0], t);
  if (calls.length === 1) return first;
  const steps = calls.map((event) => readOne(event, t));
  const result = editsResult(calls, t);
  const durations = steps.flatMap(({ durationMs }) => durationMs ?? []);
  return {
    title: first.title,
    ...(result ? { result: oneLine(result, RESULT_CHARS) } : {}),
    failed: steps.some(({ failed }) => failed),
    running: steps.some(({ running }) => running),
    icon: first.icon,
    summary: first.summary,
    // A sum that leaves a call out would say the edits took less time than they did.
    ...(durations.length === steps.length
      ? { durationMs: durations.reduce((sum, duration) => sum + duration, 0) }
      : {}),
  };
}
