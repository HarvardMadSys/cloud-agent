import type { AgentEvent } from '../types';
import type { ConversationTurnDescription } from './conversationTurnNavigation';

/**
 * Rows that are the agent's work: a tool call and its result, or a command's
 * output. A turn with any of them did something the reader can see. A reply
 * (`message`) counts only when it has text, as in the durable copy.
 */
const WORK_ROWS = new Set<AgentEvent['kind']>(['tool_use', 'tool_result', 'terminal']);

/**
 * Lifecycle rows that say where a turn's answer went, or that the owner ended
 * it: a pull request the platform opened, where a log records one, is the
 * turn's answer, and a turn the owner stopped says so itself.
 */
const ANSWERED_OR_STOPPED = new Set([
  'published',
  'shared_snapshot_published',
  'cancelled_by_owner',
]);

/**
 * Whether a turn that completed ended without a reply: no answer, no tool
 * call, no command output, and no pull request opened for it.
 *
 * The run keeps its Done state, since the agent's CLI ended the turn at its
 * own boundary, but a transcript that shows only "Agent finished" reads as an
 * answer that is missing, so the reader is told and can try again (#1693).
 * Every runtime is read the same way, from the rows the transcript draws.
 *
 * A turn that ran tools and wrote no closing text did its work, which its
 * calls show, so it is not one. A turn that only reasoned is: the reasoning
 * is not addressed to the reader, and it still owes them an answer. A turn
 * that failed or was stopped has its own card (`OutcomeCard`).
 *
 * Only a turn that succeeded without a pull request (`needs_review`) can be
 * one. A turn that opened one is `done` (`toDisplayState` reads the turn's own
 * `published_pr_url`, never the conversation's), and that pull request is its
 * answer, whatever its log recorded. The conversation's link (`job.prUrl`)
 * can name a pull request an earlier turn opened, so it says nothing here.
 */
export function endedWithoutReply(
  turn: Pick<ConversationTurnDescription, 'state' | 'events' | 'messages' | 'fallbackResponses'>,
): boolean {
  if (turn.state !== 'needs_review') return false;
  for (const event of turn.events) {
    if (WORK_ROWS.has(event.kind)) return false;
    if (event.kind === 'message' && event.text.trim() !== '') return false;
    if (event.kind === 'lifecycle' && ANSWERED_OR_STOPPED.has(event.text)) return false;
  }
  return ![...turn.messages, ...turn.fallbackResponses].some(
    (message) => message.role === 'assistant' && message.content.trim() !== '',
  );
}
