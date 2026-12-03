import { useEffect, useState } from 'react';

import { getAgentConfig } from '@/lib/api/agents';
import type { SkillLimits } from '@/lib/skillLimits';

/**
 * Read current limits whenever a skill editor or import dialog opens.
 *
 * Undefined until /config answers, and if it cannot: the server still checks
 * every write against them.
 */
export function useSkillLimits(): SkillLimits | undefined {
  const [limits, setLimits] = useState<SkillLimits>();
  useEffect(() => {
    let current = true;
    getAgentConfig()
      .then((config) => {
        if (current) setLimits(config.skill_limits);
      })
      .catch(() => {});
    return () => {
      current = false;
    };
  }, []);
  return limits;
}
