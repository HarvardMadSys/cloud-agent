'use client';

import { useAuth } from '@/components/providers';
import { useAgentChangeStream } from './agentPush';

export function AgentChangeStream() {
  const { state } = useAuth();
  useAgentChangeStream(state.user?.id);
  return null;
}
