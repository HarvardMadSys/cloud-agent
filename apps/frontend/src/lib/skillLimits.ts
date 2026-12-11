/** What /config advertises about skills; the control plane checks every write against it. */
export interface SkillLimits {
  max_selected: number;
  max_selection_bytes: number;
  max_skill_bytes: number;
  max_name_length: number;
  max_description_length: number;
}

/**
 * The largest skill the API takes, whatever /config says: its own cap on a
 * skill's text, and the most `skills.max_skill_bytes` can be set to. Nothing
 * larger can be saved, so it bounds an upload while the limits are unknown.
 */
export const MAX_SKILL_BYTES = 64 * 1024;
