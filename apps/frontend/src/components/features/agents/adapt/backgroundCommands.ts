// The commands a turn's agent left in the background. Only Claude Code records enough to tell: the
// `Bash` result names the task (`backgroundTaskId`), and its end is a recorded
// `background_task_ended` or the agent's own stop or read of it. A `&` or `nohup` in a command
// proves nothing.

import { asRecord } from '@/lib/record';
import type { AgentEvent, ToolUseEvent } from '../types';

export const BACKGROUND_TASK_ENDED = 'background_task_ended';

interface BackgroundCommand {
  taskId: string;
  command: string;
  outputPath?: string;
}

const END_STATUSES = new Set(['completed', 'failed', 'stopped', 'killed']);
const STOP_TOOLS = new Set(['taskstop', 'killshell', 'killbash']);
const READ_TOOLS = new Set(['taskoutput', 'bashoutput']);
const TASK_KEYS = ['task_id', 'shell_id', 'bash_id'];
/**
 * Where a launch's notice says the output goes, before Claude Code 2.1.334 recorded the path on
 * its own.
 */
const OUTPUT_FILE = /Output is being written to: (\S+?\.output)\b/;

function nonEmpty(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined;
}

export function backgroundTaskId(row: AgentEvent): string | undefined {
  if (row.kind !== 'tool_use' || row.tool.toLowerCase() !== 'bash') return undefined;
  return nonEmpty(asRecord(row.structuredOutput).backgroundTaskId);
}

/** The background task a call started, a command's or a subagent's. */
export function startedTaskId(row: AgentEvent): string | undefined {
  if (row.kind !== 'tool_use') return undefined;
  const result = asRecord(row.structuredOutput);
  return result.status === 'async_launched' ? nonEmpty(result.agentId) : backgroundTaskId(row);
}

/** A main-conversation call whose result was received: the only kind that proves anything here. */
function answeredMainCall(event: AgentEvent): event is ToolUseEvent {
  return event.kind === 'tool_use' && !event.parentToolUseId && event.resultState === 'received';
}

function namedTask(row: ToolUseEvent): string | undefined {
  const input = asRecord(row.input);
  return TASK_KEYS.map((key) => nonEmpty(input[key])).find(Boolean);
}

function endsNamedTask(row: ToolUseEvent): boolean {
  const tool = row.tool.toLowerCase();
  if (STOP_TOOLS.has(tool)) return true;
  if (!READ_TOOLS.has(tool)) return false;
  const result = asRecord(row.structuredOutput);
  const status = nonEmpty(asRecord(result.task).status) ?? nonEmpty(result.status);
  return status !== undefined && END_STATUSES.has(status);
}

/** A task id is unique only within its attempt's process. */
function attemptTask(row: ToolUseEvent, taskId: string): string {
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

function outputPath(row: ToolUseEvent): string | undefined {
  const recorded = nonEmpty(asRecord(row.structuredOutput).backgroundOutputPath);
  if (recorded) return recorded;
  return row.output ? OUTPUT_FILE.exec(row.output.join('\n'))?.[1] : undefined;
}

/**
 * The commands started in the background with no end recorded, oldest first. A subagent's
 * background work is its own.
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
      command: nonEmpty(asRecord(event.input).command) ?? event.detail,
      ...(path ? { outputPath: path } : {}),
    });
  }
  return commands;
}
