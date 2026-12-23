import type { AgentEvent } from '../types';
import type { ConversationTurnDescription } from './conversationTurnNavigation';

/** A turn with any of these did something the reader can see. */
const WORK_ROWS = new Set<AgentEvent['kind']>(['tool_use', 'tool_result']);

/**
 * A pull request the platform opened is the turn's answer, and a turn the owner stopped says so
 * itself.
 */
const ANSWERED_OR_STOPPED = new Set([
  'published',
  'shared_snapshot_published',
  'cancelled_by_owner',
]);

/**
 * Whether a completed turn ended without a reply: no answer, tool call, command output or pull
 * request. A turn that only reasoned did, since reasoning is not addressed to the reader. Only a
 * turn without its own pull request (`needs_review`) can be one; `job.prUrl` may name an earlier
 * turn's, so it says nothing here.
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
    (message) =>
      message.role === 'assistant' &&
      (message.content.trim() !== '' || message.unreadReport !== undefined),
  );
}
