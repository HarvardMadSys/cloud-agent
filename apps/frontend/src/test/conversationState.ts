import type { AgentJobState, ConversationState } from '@/components/features/agents/types';
import type { AgentJobApiState } from '@/lib/api/agents';

/** `conversation_state` for a conversation whose only turn is in `state`. */
export function soleTurnConversationState(
  state: AgentJobState | AgentJobApiState,
): ConversationState {
  if (state === 'running' || state === 'queued' || state === 'failed') return state;
  return 'idle';
}
