import type { AgentThreadMessageApi } from '@/lib/api/agents';

export function mapThreadMessage(message: AgentThreadMessageApi) {
  return {
    id: message.id,
    role: message.role,
    content: message.content,
    jobId: message.job_id,
    ...(message.mid_turn ? { midTurn: true } : {}),
    ...(message.content_truncated
      ? { contentTruncated: true, nextOffset: message.next_offset }
      : {}),
  };
}
