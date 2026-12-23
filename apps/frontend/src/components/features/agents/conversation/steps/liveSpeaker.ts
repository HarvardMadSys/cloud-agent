import type { LiveTool } from '../../trajectory/agentLiveStatus';
import type { ToolUseEvent } from '../../types';
import type { ChatBlock, ChatRow, StepGroupBlock, SubagentChatRow } from './types';

/** Whether `event` is the running call, and its row still says so. */
export function isLiveCall(event: ToolUseEvent, tool: LiveTool | undefined): boolean {
  if (!tool || event.resultState !== 'waiting') return false;
  return event.id === undefined
    ? event.sourceEventId !== undefined && event.sourceEventId === tool.call.sourceEventId
    : event.id === tool.call.id;
}

/** Whether the running call is this row's, or that of a subagent whose calls it holds. */
export function drawsLiveCall(row: ChatRow, tool: LiveTool | undefined): boolean {
  if (!tool) return false;
  if (row.kind === 'step') return row.calls.some(({ event }) => isLiveCall(event, tool));
  if (row.kind !== 'subagent') return false;
  return isLiveCall(row.call.event, tool) || row.steps.some((step) => drawsLiveCall(step, tool));
}

/**
 * The drawn row of a subagent that runs on after the call that started it, such as one sent to the
 * background, while the running call is its own. Closed, that row stays as it was recorded and does
 * not show the call.
 */
export function backgroundCaller(
  blocks: readonly ChatBlock[],
  tool: LiveTool | undefined,
): SubagentChatRow | undefined {
  return blocks
    .flatMap((block) => (block.kind === 'group' ? block.rows : []))
    .find(
      (row): row is SubagentChatRow =>
        row.kind === 'subagent' &&
        row.call.event.resultState !== 'waiting' &&
        drawsLiveCall(row, tool),
    );
}

/** The group with the running call. */
export function callingGroup(
  blocks: readonly ChatBlock[],
  tool: LiveTool | undefined,
): StepGroupBlock | undefined {
  return blocks.findLast(
    (block): block is StepGroupBlock =>
      block.kind === 'group' && block.rows.some((row) => drawsLiveCall(row, tool)),
  );
}

/** A setup still going on, or a request being retried: its row says what the run waits for. */
function saysWait(row: ChatRow): boolean {
  if (row.kind === 'setup') return row.state === 'running';
  return row.kind === 'event' && row.event.kind === 'model_retry' && row.newest === true;
}

/**
 * The block of a running turn that says what the agent does now, so that nothing else does: the
 * running call's own row, else the last block when it is a stretch or a row that says what the run
 * waits for. Undefined where the end of the transcript has to say it. `silent` are the rows that
 * hold the running call and do not show it.
 */
export function liveSpeaker(
  blocks: readonly ChatBlock[],
  tool: LiveTool | undefined,
  silent: readonly ChatRow[] = [],
): ChatBlock | undefined {
  const calling = blocks.findLast(
    (block) =>
      block.kind === 'group' &&
      block.rows.some((row) => !silent.includes(row) && drawsLiveCall(row, tool)),
  );
  if (calling) return calling;
  const last = blocks.at(-1);
  if (last?.kind === 'row') return saysWait(last.row) ? last : undefined;
  return last?.kind === 'stretch' ? last : undefined;
}
