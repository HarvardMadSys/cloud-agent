import type { AgentThreadMessageApi } from '@/lib/api/agents';
import { withoutReminders } from './reminders';

export function mapThreadMessage(message: AgentThreadMessageApi) {
  return {
    id: message.id,
    role: message.role,
    content: message.role === 'assistant' ? withoutReminders(message.content) : message.content,
    jobId: message.job_id,
    ...(message.mid_turn ? { midTurn: true } : {}),
    ...(message.content_truncated
      ? { contentTruncated: true, nextOffset: message.next_offset }
      : {}),
  };
}
