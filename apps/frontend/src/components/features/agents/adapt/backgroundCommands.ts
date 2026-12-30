// The commands a turn's agent left in the background. Only Claude Code records enough to tell, and
// the agent's own stop or read of a command ends it as well as the notice that it is over. A `&` or
// `nohup` in a command proves nothing.

import { asRecord } from '@/lib/record';
import type { AgentEvent, ToolUseEvent } from '../types';

interface BackgroundCommand {
  taskId: string;
  command: string;
  outputPath?: string;
}

/**
 * Where a launch's notice says the output goes, before Claude Code 2.1.334 recorded the path on
 * its own.
 */
const OUTPUT_FILE = /Output is being written to: (\S+?\.output)\b/;

function nonEmpty(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined;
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
  return events.flatMap((event) => {
    if (event.kind !== 'tool_use' || event.starter || event.tool.toLowerCase() !== 'bash')
      return [];
    if (!event.taskId || event.backgroundEnd) return [];
    const path = outputPath(event);
    return {
      taskId: event.taskId,
      command: nonEmpty(asRecord(event.input).command) ?? event.detail,
      ...(path ? { outputPath: path } : {}),
    };
  });
}
