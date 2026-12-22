import type { SkillLimits } from '@/lib/skillLimits';
import { useAgentConfig } from '../useAgentConfig';

/**
 * Undefined until /config answers: the server still checks every write. A dialog opened again shows
 * the limits it had while it reads them again.
 */
export function useSkillLimits(): SkillLimits | undefined {
  return useAgentConfig().data?.skill_limits;
}
