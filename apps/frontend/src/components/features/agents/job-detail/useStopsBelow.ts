import { usePhone } from '@/lib/phoneScreen';
import { hasLostContext } from '../conversationJob';
import type { AgentJob } from '../types';

/** Whether the message box has Stop in the header's place, as a phone's does while it shows. */
export function useStopsBelow(job: AgentJob, subagentShown: boolean): boolean {
  const phone = usePhone();
  return phone && !subagentShown && !job.archivedAt && !hasLostContext(job);
}
