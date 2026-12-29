import { getAgentJobThread, listSideChats } from '@/lib/api/agents';
import { keptRead } from '@/lib/query/keptRead';

/** A task's side chats, for its workspace. */
export const sideChats = keptRead(
  'sideChats',
  (_signal, threadId: string) => listSideChats(threadId),
  { most: 20 },
);

/** The turns of one side chat, by the id of any of them. */
export const sideChatTurns = keptRead(
  'sideChatTurns',
  (_signal, jobId: string) => getAgentJobThread(jobId),
  { most: 1 },
);
