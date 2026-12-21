// A tool step read as the call it describes, for the views of the trajectory:
// its row, its search text and its inspector. `readToolCall` reads the
// arguments; this module hands it what a step recorded.

import { lastLines, readToolCall, type ToolCallReading } from '../conversation/toolCallReading';
import { asRecord } from './payload';
import { preview } from './trajectory';
import type { TrajectoryStep } from './trajectorySteps';

/** A tool step's reading, or null for any other step and any call `readToolCall` does not read. */
export function stepReading(step: TrajectoryStep): ToolCallReading | null {
  if (step.kind !== 'tool' || !step.toolName || step.payloadValue === undefined) return null;
  // An ACP agent names a call by a title and records its kind beside it.
  const nativeKind = asRecord(step.sourceEvents[0]?.payload).kind;
  return readToolCall({
    tool: step.toolName,
    input: step.payloadValue,
    mcpServer: step.mcpServer,
    ...(typeof nativeKind === 'string' ? { nativeKind } : {}),
  });
}

/**
 * Whether a tool row shows what its call returned, when it returned anything.
 * A command's output says how it went; a read's is the file and a change's a
 * confirmation, which the row leaves to the inspector unless the call failed.
 */
export function rowShowsResult(step: TrajectoryStep, reading: ToolCallReading | null): boolean {
  if (step.kind !== 'tool' || !(step.result || step.outputPreview)) return false;
  return reading === null || reading.kind === 'command' || step.status === 'failed';
}

/**
 * What a tool row shows of its call's result, on one line. A command shows its
 * output's last line, which is where it says how it ended; any other call the
 * start of its result.
 */
export function rowResultText(step: TrajectoryStep, reading: ToolCallReading | null): string {
  const text = step.result?.text ?? step.outputPreview ?? '';
  return preview(reading?.kind === 'command' ? lastLines(text, 1).lines.join('') : text);
}
