import type { AgentAdminSettings } from '@/lib/api/adminSettings';

/** `a`, `a and b`, `a, b and c`. */
export function listed(names: string[]): string {
  const last = names[names.length - 1];
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${last}` : last;
}

/**
 * Saved secrets that a change of the settings `changed` would send somewhere new, each with what to
 * do about it. The server refuses such a change unless the same save replaces or removes the
 * secret, because a write-only value must not follow its destination unseen.
 */
export function secretsToEnterAgain(
  changed: ReadonlySet<string>,
  { definitions, secret_configured: configured }: AgentAdminSettings,
): Record<string, string> {
  const labels = new Map(definitions.map((field) => [field.key, field.label]));
  const found: Record<string, string> = {};
  for (const { key, label, secret, sent_to: sentTo = [] } of definitions) {
    if (!secret || !configured[key] || changed.has(key)) continue;
    const moved = sentTo.filter((destination) => changed.has(destination));
    if (!moved.length) continue;
    found[key] =
      `Enter ${label} again, or remove it, to change ` +
      `${listed(moved.map((destination) => labels.get(destination) ?? destination))}: ` +
      'a saved secret is sent only where it was entered for.';
  }
  return found;
}
