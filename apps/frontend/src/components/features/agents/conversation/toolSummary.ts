import type { AgentEvent } from '../types';
import { parseToolActivity } from './toolActivity';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;
const SUMMARY_LIMIT = 180;

const COMMAND_TOOLS = [
  'bash',
  'shell',
  'exec_command',
  'shell_command',
  'execute_command',
  'run_command',
];
const FILE_TOOLS = [
  'read',
  'read_file',
  'readfile',
  'edit',
  'edit_file',
  'editfile',
  'multiedit',
  'write',
  'write_file',
  'writefile',
];
const SEARCH_TOOLS = [
  'search',
  'grep',
  'glob',
  'ripgrep',
  'search_files',
  'text_search',
  'find_files',
];
const FETCH_TOOLS = ['webfetch', 'web_fetch', 'fetch'];
const WEB_SEARCH_TOOLS = ['websearch', 'web_search'];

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

function compact(value: string): string {
  const line = value.replace(/\s+/g, ' ').trim();
  return line.length > SUMMARY_LIMIT ? `${line.slice(0, SUMMARY_LIMIT - 1).trimEnd()}…` : line;
}

function toolKey(tool: string): string {
  return tool.split(/\.|__/).at(-1)?.toLowerCase() ?? '';
}

/**
 * A recorded detail, unless it is only the call's arguments written out: a
 * runtime that records no detail is given its serialized input instead, and a
 * dump of braces cut to a chip's width says nothing a reader can use.
 */
function readableDetail(detail: string): string | undefined {
  const value = detail.trim();
  const serialized =
    (value.startsWith('{') && value.endsWith('}')) ||
    (value.startsWith('[') && value.endsWith(']'));
  return serialized ? undefined : value;
}

/**
 * What a task-list call is about: the task it marks in progress, the one task
 * it names, or how many of its tasks it marks completed. Read only from the
 * recorded list, never from whether the call succeeded.
 */
function taskSubject(event: ToolUseEvent): string | undefined {
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  if (activity?.kind !== 'tasks' || activity.tasks.length === 0) return undefined;
  const { tasks } = activity;
  const active = tasks.find((task) => task.status === 'in_progress');
  if (active) return active.subject;
  if (tasks.length === 1) return tasks[0].subject;
  const completed = tasks.filter((task) => task.status === 'completed').length;
  return `${completed}/${tasks.length}`;
}

/** The text of one double-quoted shell word, or nothing if `body` is not exactly one. */
function doubleQuoted(body: string): string | undefined {
  let out = '';
  for (let index = 1; index < body.length - 1; index += 1) {
    const char = body[index];
    const next = body[index + 1];
    if (char === '"') return undefined;
    if (char === '\\' && '\\"$`'.includes(next)) {
      // A backslash before the closing quote leaves the word unclosed.
      if (index === body.length - 2) return undefined;
      out += next;
      index += 1;
    } else out += char;
  }
  return out;
}

/**
 * The text of one single-quoted shell word, or nothing if it is not one. A
 * quote inside it is written `'\''` or `'"'"'`, the two usual spellings.
 */
function singleQuoted(body: string): string | undefined {
  const parts = body.slice(1, -1).split(/'\\''|'"'"'/);
  return parts.some((part) => part.includes("'")) ? undefined : parts.join("'");
}

/**
 * The command a shell was asked to run. Codex records each command wrapped as
 * `/bin/bash -lc '…'`; the wrapper is the same on every call and would push
 * the command itself out of a chip's width. A command that does not take
 * exactly that form reads as recorded, and the record itself keeps it whole.
 */
export function shellCommand(command: string): string {
  const wrapped = /^(?:\/usr)?\/bin\/(?:ba|z)?sh\s+-l?c\s+([\s\S]+)$/.exec(command.trim());
  if (!wrapped) return command;
  const body = wrapped[1].trim();
  const quote = body.length > 1 && body[0] === body.at(-1) ? body[0] : '';
  const inner = quote === '"' ? doubleQuoted(body) : quote === "'" ? singleQuoted(body) : undefined;
  return inner ?? body;
}

function commandSubject(event: ToolUseEvent, input: Record<string, unknown>): string | undefined {
  const command = text(input.command, input.cmd, typeof event.input === 'string' && event.input);
  return command ? shellCommand(command) : text(input.description);
}

function subjectOf(event: ToolUseEvent, input: Record<string, unknown>): string | undefined {
  const key = toolKey(event.tool);
  if (COMMAND_TOOLS.includes(key)) return commandSubject(event, input);
  if (FILE_TOOLS.includes(key)) return text(input.file_path, input.path, input.filePath);
  if (SEARCH_TOOLS.includes(key)) {
    const query = text(input.query, input.pattern, input.glob);
    const path = text(input.path, input.directory);
    return query && path ? `${query} in ${path}` : (query ?? path);
  }
  if (FETCH_TOOLS.includes(key)) return text(input.url);
  if (WEB_SEARCH_TOOLS.includes(key)) return text(input.query);
  return taskSubject(event);
}

/** Describe recorded arguments only; a tool name or command never implies success. */
export function toolSummary(event: ToolUseEvent): string {
  const input = record(event.input);
  const subject = subjectOf(event, input) ?? text(input.description, readableDetail(event.detail));
  const tool = text(event.tool) ?? 'Tool';
  return compact(subject ? `${tool}: ${subject}` : tool);
}

/**
 * What kind of work a call did, for the icon its chip shows. Read from the
 * call's name and recorded arguments; it never says how the call ended. A call
 * to an MCP server is that whatever its name, as `parseToolActivity` reads it.
 */
export type ToolKind =
  | 'read'
  | 'search'
  | 'command'
  | 'edit'
  | 'web'
  | 'subagent'
  | 'tasks'
  | 'mcp'
  | 'other';

const KIND_NAMES: [ToolKind, string[]][] = [
  ['web', ['web', ...FETCH_TOOLS]],
  ['search', ['grep', 'glob', 'search', 'find']],
  ['command', ['bash', 'shell', 'exec', 'command', 'terminal']],
  ['edit', ['edit', 'write', 'patch', 'replace']],
  ['read', ['read', 'view']],
];

export function toolKind(event: Pick<ToolUseEvent, 'tool' | 'input' | 'mcpServer'>): ToolKind {
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  if (activity) return activity.kind === 'tasks' ? 'tasks' : 'subagent';
  if (event.tool.startsWith('mcp__') || event.mcpServer) return 'mcp';
  const key = toolKey(event.tool);
  return KIND_NAMES.find(([, names]) => names.some((name) => key.includes(name)))?.[0] ?? 'other';
}

/** Keep unresolved, interrupted, and failed calls visible when completed activity folds. */
export function toolNeedsAttention(event: ToolUseEvent): boolean {
  if (event.outputIsError) return true;
  if (
    event.resultState &&
    ['failed', 'cancelled', 'unknown', 'not_recorded', 'waiting'].includes(event.resultState)
  ) {
    return true;
  }
  // An empty recorded output still constitutes a result. Explicit received state
  // also records completion when a runtime omits the result body.
  return event.resultState !== 'received' && event.output === undefined;
}
