export type { ConversationState } from '../types';

export const CONVERSATION_STATE_KEYS = {
  queued: 'conversation.state.queued',
  running: 'conversation.state.running',
  idle: 'conversation.state.idle',
  failed: 'conversation.state.failed',
} as const;
