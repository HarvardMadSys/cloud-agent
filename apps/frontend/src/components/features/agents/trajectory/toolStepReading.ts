// A tool step read as the call it describes, for its row, its search text and its inspector.

import {
  lastLines,
  readToolCall,
  type RecordedCall,
  type ToolCallReading,
} from '../conversation/toolCallReading';
import { asRecord } from '@/lib/record';
import { withoutErrorTag } from './taskStepText';
import { preview } from './trajectory';
import type { TrajectoryStep } from './trajectorySteps';

// A step's call, kept per step: `readToolCall` keeps a reading by its call, and text arguments have
// no object of their own to key it by.
const calls = new WeakMap<TrajectoryStep, RecordedCall>();

/** Null for any other step and any call `readToolCall` does not read. */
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
 * Whether a tool row shows what its call returned: a read's or a change's result is left to the
 * inspector unless the call failed.
 */
export function rowShowsResult(step: TrajectoryStep, reading: ToolCallReading | null): boolean {
  if (step.kind !== 'tool' || !(step.result || step.outputPreview)) return false;
  return reading === null || reading.kind === 'command' || step.status === 'failed';
}

/**
 * One line of its call's result: a command's last output line with a letter or digit, where it says
 * how it ended, or the start of any other result.
 */
export function rowResultText(step: TrajectoryStep, reading: ToolCallReading | null): string {
  const text = withoutErrorTag(step.result?.text ?? step.outputPreview ?? '');
  if (reading?.kind !== 'command') return preview(text);
  const lines = text.split('\n');
  return preview(
    lines.findLast((line) => /[\p{L}\p{N}]/u.test(line)) ?? lastLines(text, 1).lines[0],
  );
}
