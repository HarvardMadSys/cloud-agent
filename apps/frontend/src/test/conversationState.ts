import type { AgentJobState, ConversationState } from '@/components/features/agents/types';
import type { AgentJobApiState } from '@/lib/api/agents';

/**
 * What the control plane reports as `conversation_state` for a conversation
 * whose only turn is in `state`, for fixtures that change the turn's state.
 * A conversation with a later turn still active reports that turn instead, and
 * a fixture for one says so explicitly.
 */
export function soleTurnConversationState(
  state: AgentJobState | AgentJobApiState,
): ConversationState {
  if (state === 'running' || state === 'queued' || state === 'failed') return state;
  return 'idle';
}
