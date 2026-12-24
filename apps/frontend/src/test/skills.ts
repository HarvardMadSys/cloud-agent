import type { SkillSummaryApi } from '@/lib/api/skills';

/** A library skill the owner wrote, as the list sends it. */
export function skillSummary(overrides: Partial<SkillSummaryApi> = {}): SkillSummaryApi {
  return {
    id: 1,
    name: 'Review',
    description: '',
    revision: 1,
    source: 'created',
    source_url: null,
    source_revision: null,
    default_enabled: false,
    content_revision: 1,
    instruction_bytes: 0,
    created_at: '',
    updated_at: '',
    ...overrides,
  };
}
