// What on the Overview needs an administrator, said once at the top of the
// page. Each line repeats a count an area below already shows (applications
// waiting, failed turns, servers not online, security checks that failed or
// warn) and leads where that area leads. Nothing is decided here that the
// areas do not decide themselves.

import type { AdminOverview, AdminSecurityChecks } from '@/lib/api/adminOverview';

import type { ServerSummary } from '../hosts/serverStatus';
import { SERVERS_HREF } from '../serverName';
import { number } from '../shared';
import { failedTurnsHref, isOnline, PENDING_HREF, waitedFor } from './present';
import { checkRow } from './security';

/** The id of the security checklist's heading, which the lines about checks open. */
export const SECURITY_ID = 'overview-security';

/** How many names a line lists before it counts the rest. */
const NAMED = 5;

export interface AttentionItem {
  key: string;
  tone: 'warning' | 'error';
  text: string;
  /** A page, or `#id` for an area of this page. */
  href: string;
  action: string;
  /** The area the line is about, which the link's accessible name adds. */
  area: string;
}

const capital = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

function named(names: string[]): string {
  const shown = names.slice(0, NAMED).join(', ');
  return names.length > NAMED ? `${shown} and ${number(names.length - NAMED)} more` : shown;
}

function overviewItems(overview: AdminOverview, now: number): AttentionItem[] {
  const items: AttentionItem[] = [];
  const { pending_applications: pending, failed_turns: failed } = overview;
  if (pending.count > 0) {
    const oldest = pending.oldest_submitted_at
      ? `, the oldest for ${waitedFor(pending.oldest_submitted_at, now)}`
      : '';
    items.push({
      key: 'pending',
      tone: 'warning',
      text: `${number(pending.count)} ${pending.count === 1 ? 'application' : 'applications'} waiting for review${oldest}`,
      href: PENDING_HREF,
      action: 'Review',
      area: 'Waiting for approval',
    });
  }
  if (failed.count > 0) {
    items.push({
      key: 'failed-turns',
      tone: 'error',
      text: `${number(failed.count)} ${failed.count === 1 ? 'turn' : 'turns'} created in the last 24 hours failed`,
      href: failedTurnsHref(failed),
      action: 'Open in Activity',
      area: 'Failed turns',
    });
  }
  return items;
}

function serverItems(servers: ServerSummary[]): AttentionItem[] {
  const down = servers.filter((server) => !isOnline(server));
  if (down.length === 0) return [];
  const names = down.map((server) => `${server.name} (${capital(server.status)})`);
  return [
    {
      key: 'servers',
      tone: 'warning',
      text: `${number(down.length)} of ${number(servers.length)} ${servers.length === 1 ? 'server' : 'servers'} not online: ${named(names)}`,
      href: SERVERS_HREF,
      action: 'Open Servers',
      area: 'Servers',
    },
  ];
}

function securityItems(security: AdminSecurityChecks, now: number): AttentionItem[] {
  const titles = (status: 'failed' | 'warning') =>
    security.checks
      .filter((check) => check.status === status)
      .map((check) => checkRow(check, security.generated_at, now).title);
  const items: AttentionItem[] = [];
  const failed = titles('failed');
  if (failed.length > 0) {
    items.push({
      key: 'security-failed',
      tone: 'error',
      text: `${number(failed.length)} security ${failed.length === 1 ? 'check' : 'checks'} failed: ${named(failed)}`,
      href: `#${SECURITY_ID}`,
      action: 'See the checks',
      area: 'Security checklist',
    });
  }
  const warnings = titles('warning');
  if (warnings.length > 0) {
    items.push({
      key: 'security-warning',
      tone: 'warning',
      text: `${number(warnings.length)} security ${warnings.length === 1 ? 'check has' : 'checks have'} a warning: ${named(warnings)}`,
      href: `#${SECURITY_ID}`,
      action: 'See the checks',
      area: 'Security checklist',
    });
  }
  return items;
}

/** The lines for what has been read so far, in the order of the areas below. */
export function attentionItems(
  read: {
    overview: AdminOverview | null;
    servers: ServerSummary[] | null;
    security: AdminSecurityChecks | null;
  },
  now: number = Date.now(),
): AttentionItem[] {
  return [
    ...(read.overview ? overviewItems(read.overview, now) : []),
    ...(read.servers ? serverItems(read.servers) : []),
    ...(read.security ? securityItems(read.security, now) : []),
  ];
}
