export interface SkillLimits {
  max_selected: number;
  max_selection_bytes: number;
  max_skill_bytes: number;
  max_name_length: number;
  max_description_length: number;
}

/** The API's own cap on a skill's text; it bounds an upload while /config's limits are unknown. */
export const MAX_SKILL_BYTES = 64 * 1024;
