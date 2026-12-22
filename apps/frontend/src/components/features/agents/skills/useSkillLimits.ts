import type { SkillLimits } from '@/lib/skillLimits';
import { useAgentConfig } from '../useAgentConfig';

/**
 * Read current limits whenever a skill editor or import dialog opens.
 *
 * Undefined until /config answers, and if it cannot: the server still checks
 * every write against them. A dialog opened again shows the limits it had
 * while it reads them again.
 */
export function useSkillLimits(): SkillLimits | undefined {
  return useAgentConfig().data?.skill_limits;
}
