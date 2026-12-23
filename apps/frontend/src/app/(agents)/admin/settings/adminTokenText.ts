import type { AdminToken, AdminTokenScope } from '@/lib/api/adminTokens';

import type { StatusTone } from '@/components/ui/StatusText';

export const SCOPES: { value: AdminTokenScope; label: string; description: string }[] = [
  {
    value: 'read',
    label: 'Read',
    description:
      'Reads servers, runs, sandboxes, usage, settings and the audit log. Changes nothing.',
  },
  {
    value: 'deploy',
    label: 'Deploy',
    description:
      'Reads, and pauses and resumes new work on a server, as a deployment does while it replaces the control plane.',
  },
  {
    value: 'servers',
    label: 'Servers',
    description:
      'Reads, and adds, checks, pauses, resumes, renews, replaces and removes servers and their operations.',
  },
];

export const OUT_OF_REACH =
  'No token can change accounts, settings or admin tokens, or read accounts, conversations or sandbox trajectories. Those need an administrator signed in.';

export function scopeLabel(scope: AdminTokenScope): string {
  return SCOPES.find((item) => item.value === scope)?.label ?? scope;
}

export function expiryChoices(defaultDays: number, maxDays: number): number[] {
  return [...new Set([7, 30, defaultDays, 180, maxDays])]
    .filter((days) => days >= 1 && days <= maxDays)
    .sort((first, second) => first - second);
}

export function daysLabel(days: number): string {
  if (days === 365) return '1 year';
  return days === 1 ? '1 day' : `${days} days`;
}

/** The server checks the same rule. */
export const NAME_RULE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export const NAME_HINT =
  'Up to 64 letters, digits, dots, dashes and underscores, starting with a letter or digit. The Audit log shows it.';

/** In UTC, such as "Mar 21, 2027". */
export function day(iso: string): string {
  return new Date(iso).toLocaleDateString('en-US', { dateStyle: 'medium', timeZone: 'UTC' });
}

const BADGES: Record<string, { label: string; tone: StatusTone }> = {
  active: { label: 'Active', tone: 'success' },
  expired: { label: 'Expired', tone: 'neutral' },
  revoked: { label: 'Revoked', tone: 'neutral' },
  key_rotated: {
    label: 'Ended: the session secret was rotated',
    tone: 'neutral',
  },
  owner_not_admin: {
    label: 'Owner is not an admin',
    tone: 'warning',
  },
};

export function stateBadge(token: AdminToken): { label: string; tone: StatusTone } {
  return (
    (token.state && BADGES[token.state]) ?? {
      label: 'State unknown',
      tone: 'neutral',
    }
  );
}

export function stateNote(token: AdminToken): string | null {
  if (token.state === 'revoked' && token.revoked_at) {
    return `Revoked ${day(token.revoked_at)}. Its requests are refused.`;
  }
  if (token.state === 'expired') {
    return `Expired ${day(token.expires_at)}. Its requests are refused. Revoke it to free its name for a new token.`;
  }
  if (token.state === 'key_rotated') {
    return 'It was made before AGENT_LOCAL_SESSION_SECRET was rotated, so its requests are refused. Revoke it to free its name, and create a new token for its job.';
  }
  if (token.state === 'owner_not_admin') {
    return 'Its requests are refused while its owner is not an administrator.';
  }
  if (token.state === null) return 'Whether its owner is still an administrator could not be read.';
  return null;
}
