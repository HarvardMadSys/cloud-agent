import type { AdminSettingDefinition, AgentAdminSettings } from '@/lib/api/adminSettings';

import type { Changes } from './settingRefusals';

/** `a`, `a and b`, `a, b and c`. */
export function listed(names: string[]): string {
  const last = names[names.length - 1];
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${last}` : last;
}

/**
 * Saved secrets that `changes` would send somewhere new, each with what to do about it. The server
 * refuses such a change unless the same save replaces or clears the secret, because a write-only
 * value must not follow its destination unseen.
 */
export function secretsToEnterAgain(
  fields: AdminSettingDefinition[],
  changes: Changes,
  snapshot: AgentAdminSettings,
): Record<string, string> {
  const labels = new Map(fields.map((field) => [field.key, field.label]));
  const found: Record<string, string> = {};
  for (const field of fields) {
    if (!field.secret || !snapshot.secret_configured[field.key] || field.key in changes) continue;
    const moved = (field.sent_to ?? []).filter((key) => key in changes);
    if (!moved.length) continue;
    found[field.key] =
      `Enter ${field.label} again, or clear it, to change ` +
      `${listed(moved.map((key) => labels.get(key) ?? key))}: ` +
      'a saved secret is sent only where it was entered for.';
  }
  return found;
}
