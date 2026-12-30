'use client';

import { useState } from 'react';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { useSkillLibrary } from '../skills/useSkillLibrary';

/**
 * The skills a new task runs with: the library's defaults until the owner chooses
 * (`chosenSkills`). `pendingSkillDefaults` while the defaults are not known yet, when
 * `knownSkills` is null.
 */
export function useSkillChoice(userId: string | undefined) {
  const skillLibrary = useSkillLibrary(userId);
  const [chosenSkills, setChosenSkills] = useState<SelectedSkillApi[] | null>(null);
  const selectedSkills =
    chosenSkills ?? skillLibrary.skills.filter((skill) => skill.default_enabled);
  const pendingSkillDefaults =
    chosenSkills === null && (skillLibrary.loading || !!skillLibrary.error);
  return {
    skillLibrary,
    chosenSkills,
    setChosenSkills,
    selectedSkills,
    pendingSkillDefaults,
    knownSkills: pendingSkillDefaults ? null : selectedSkills,
  };
}
