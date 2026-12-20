// What a turn's records say about the commands its agent left in the
// background.
//
// Only Claude Code records enough to tell. A `Bash` call that runs in the
// background, because the agent asked (`run_in_background`) or because its
// timeout or a message moved it there, answers with the task's id in its
// structured result (`backgroundTaskId`) and, from 2.1.334, the file its
// output goes to (`backgroundOutputPath`). The host records the task's end as
// a `background_task_ended` lifecycle event, which the transcript fold puts on
// the call that started it (`backgroundEnd`). The agent's own calls can end a
// task too: `TaskStop` (`KillShell` before it), or `TaskOutput` (`BashOutput`)
// reading it back as ended. Nothing is read from command text: a `&` or a
// `nohup` inside a command proves nothing about the process.

import type { AgentEvent } from '../types';

type ToolUseRow = Extract<AgentEvent, { kind: 'tool_use' }>;

/** The lifecycle phase the host records when a background task ends. */
export const BACKGROUND_TASK_ENDED = 'background_task_ended';

/** A command started in the background, as its call recorded it. */
export interface BackgroundCommand {
  /** The runtime's id for the task. */
  taskId: string;
  /** The command the call ran. */
  command: string;
  /** Where the runtime said the command's output goes, when it said so. */
  outputPath?: string;
}

/** How a task's own read reports that it ended. */
const END_STATUSES = new Set(['completed', 'failed', 'stopped', 'killed']);
/** Calls that stop the task they name. */
const STOP_TOOLS = new Set(['taskstop', 'killshell', 'killbash']);
/** Calls that read back the task they name, with its status. */
const READ_TOOLS = new Set(['taskoutput', 'bashoutput']);
/** The input keys those calls name their task by, newest first. */
const TASK_KEYS = ['task_id', 'shell_id', 'bash_id'];
/** Where a launch's notice says the output goes, before the path was recorded on its own. */
const OUTPUT_FILE = /Output is being written to: (\S+?\.output)\b/;

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function nonEmpty(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined;
}

/** The background task a `Bash` call started, from its own structured result. */
export function backgroundTaskId(row: AgentEvent): string | undefined {
  if (row.kind !== 'tool_use' || row.tool.toLowerCase() !== 'bash') return undefined;
  return nonEmpty(record(row.structuredOutput).backgroundTaskId);
}

/** A main-conversation call whose result was received: the only kind that proves anything here. */
function answeredMainCall(event: AgentEvent): event is ToolUseRow {
  return event.kind === 'tool_use' && !event.parentToolUseId && event.resultState === 'received';
}

function namedTask(row: ToolUseRow): string | undefined {
  const input = record(row.input);
  return TASK_KEYS.map((key) => nonEmpty(input[key])).find(Boolean);
}

/** Whether a call ended the task it names: a stop, or a read that found it ended. */
function endsNamedTask(row: ToolUseRow): boolean {
  const tool = row.tool.toLowerCase();
  if (STOP_TOOLS.has(tool)) return true;
  if (!READ_TOOLS.has(tool)) return false;
  const result = record(row.structuredOutput);
  const status = nonEmpty(record(result.task).status) ?? nonEmpty(result.status);
  return status !== undefined && END_STATUSES.has(status);
}

/** A task in its attempt: a task id names a task of its own attempt's process only. */
function attemptTask(row: ToolUseRow, taskId: string): string {
  return `${row.attemptNo}:${taskId}`;
}

function endedByCalls(events: readonly AgentEvent[]): Set<string> {
  const ended = new Set<string>();
  for (const event of events) {
    if (!answeredMainCall(event)) continue;
    const taskId = namedTask(event);
    if (taskId && endsNamedTask(event)) ended.add(attemptTask(event, taskId));
  }
  return ended;
}

function outputPath(row: ToolUseRow): string | undefined {
  const recorded = nonEmpty(record(row.structuredOutput).backgroundOutputPath);
  if (recorded) return recorded;
  return row.output ? OUTPUT_FILE.exec(row.output.join('\n'))?.[1] : undefined;
}

/**
 * The commands a turn's records show started in the background with no end
 * recorded, in the order they started. Only the main conversation's calls
 * count: a subagent's background work is its own.
 */
export function backgroundCommandsWithoutEnd(events: readonly AgentEvent[]): BackgroundCommand[] {
  const ended = endedByCalls(events);
  const commands: BackgroundCommand[] = [];
  for (const event of events) {
    if (!answeredMainCall(event) || event.backgroundEnd) continue;
    const taskId = backgroundTaskId(event);
    if (!taskId || ended.has(attemptTask(event, taskId))) continue;
    const path = outputPath(event);
    commands.push({
      taskId,
      command: nonEmpty(record(event.input).command) ?? event.detail,
      ...(path ? { outputPath: path } : {}),
    });
  }
  return commands;
}
