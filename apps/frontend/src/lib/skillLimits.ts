/** What /config advertises about skills; the control plane checks every write against it. */
export interface SkillLimits {
  max_selected: number;
  max_selection_bytes: number;
  max_skill_bytes: number;
  max_name_length: number;
  max_description_length: number;
}
