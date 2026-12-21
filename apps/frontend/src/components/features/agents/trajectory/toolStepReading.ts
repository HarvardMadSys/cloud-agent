// A tool step read as the call it describes, for the views of the trajectory:
// its row, its search text and its inspector. `readToolCall` reads the
// arguments; this module hands it what a step recorded.

import {
  lastLines,
  readToolCall,
  type RecordedCall,
  type ToolCallReading,
} from '../conversation/toolCallReading';
import { asRecord } from './payload';
import { withoutErrorTag } from './taskStepText';
import { preview } from './trajectory';
import type { TrajectoryStep } from './trajectorySteps';

// A step's call, kept per step: `readToolCall` keeps a reading by its call,
// and text arguments have no object of their own to key it by.
const calls = new WeakMap<TrajectoryStep, RecordedCall>();

/** A tool step's reading, or null for any other step and any call `readToolCall` does not read. */
export function stepReading(step: TrajectoryStep): ToolCallReading | null {
  if (step.kind !== 'tool' || !step.toolName || step.payloadValue === undefined) return null;
  let call = calls.get(step);
  if (!call) {
    // An ACP agent names a call by a title and records its kind beside it.
    const nativeKind = asRecord(step.sourceEvents[0]?.payload).kind;
    call = {
      tool: step.toolName,
      input: step.payloadValue,
      mcpServer: step.mcpServer,
      ...(typeof nativeKind === 'string' ? { nativeKind } : {}),
    };
    calls.set(step, call);
  }
  return readToolCall(call);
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
  // A runtime's wrapper tag, such as `<tool_use_error>`, is left to the inspector.
  const text = withoutErrorTag(step.result?.text ?? step.outputPreview ?? '');
  return preview(reading?.kind === 'command' ? lastLines(text, 1).lines.join('') : text);
}
