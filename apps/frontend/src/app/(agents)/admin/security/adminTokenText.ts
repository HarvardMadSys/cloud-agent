import type { AdminToken, AdminTokenScope } from '@/lib/api/adminTokens';

import type { StatusTone } from '@/components/ui/StatusText';

import { countOf } from '../shared';

const READS = 'Reads servers, runs, sandboxes, usage, settings and the audit log';
const THE_SAME = 'Reads the same';

export const SCOPES: { value: AdminTokenScope; label: string; description: string }[] = [
  {
    value: 'read',
    label: 'Read',
    description: `${READS}.`,
  },
  {
    value: 'deploy',
    label: 'Deploy',
    description: `${THE_SAME}, and pauses and resumes new work on a server.`,
  },
  {
    value: 'servers',
    label: 'Servers',
    description: `${THE_SAME}, and adds, pauses, renews, replaces and removes servers.`,
  },
];

export const OUT_OF_REACH =
  'No token can change accounts, settings or admin tokens, or read accounts, teams, conversations or sandbox trajectories.';

/** How long a token still works, or why it does not. */
export function expiryWords(token: AdminToken, now: number = Date.now()): string {
  if (token.state === 'revoked') return 'Revoked';
  if (token.state === 'key_rotated') return 'Ended';
  const left = Date.parse(token.expires_at) - now;
  if (token.state === 'expired' || left <= 0) return 'Expired';
  const hours = Math.max(1, Math.floor(left / 3_600_000));
  return hours < 24
    ? `in ${countOf(hours, 'hour', 'hours')}`
    : `in ${daysLabel(Math.floor(hours / 24))}`;
}

/** A revoked, expired or rotated-out token is refused for good. */
export function isOver(token: AdminToken): boolean {
  return ['Revoked', 'Ended', 'Expired'].includes(expiryWords(token));
}

/** What a scope reaches, told without the others beside it. */
export function scopeReach(scope: AdminTokenScope): string | undefined {
  const description = SCOPES.find((item) => item.value === scope)?.description;
  return description?.replace(THE_SAME, READS);
}

export function scopeLabel(scope: AdminTokenScope): string {
  return SCOPES.find((item) => item.value === scope)?.label ?? scope;
}

export function expiryChoices(defaultDays: number, maxDays: number): number[] {
  return [...new Set([7, 30, defaultDays, 180, maxDays])]
    .filter((days) => days >= 1 && days <= maxDays)
    .sort((first, second) => first - second);
}

export function daysLabel(days: number): string {
  return days === 365 ? '1 year' : countOf(days, 'day', 'days');
}

/** The server checks the same rule. */
export const NAME_RULE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export const NAME_HINT =
  'Up to 64 letters, digits, dots, dashes and underscores, starting with a letter or digit.';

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
    return `Revoked ${day(token.revoked_at)}.`;
  }
  if (token.state === 'key_rotated') {
    return 'Its requests are refused. Revoke it and create a new token for its job.';
  }
  if (token.state === 'owner_not_admin') {
    return 'Its requests are refused while its owner is not an administrator.';
  }
  if (token.state === null) return 'Whether its owner is still an administrator could not be read.';
  return null;
}
