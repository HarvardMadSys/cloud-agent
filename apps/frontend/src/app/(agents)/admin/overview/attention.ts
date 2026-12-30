// "Needs attention": every thing on the console that waits for an administrator, each said once,
// the most serious first. Nothing is decided here that the page a line leads to does not decide.

import { timeTitle, windowTitle } from '@/components/features/admin/dates';
import type { AdminAuditLogResponse } from '@/lib/api/admin';
import type { AdminOverview, AdminSecurityChecks, SecurityCheck } from '@/lib/api/adminOverview';
import type { Configuration } from '@/lib/api/adminConfiguration';
import type { CloudLabAutoscalingSnapshot, ComputeOperation } from '@/lib/api/compute';
import type { AdminQueueStatus } from '@/lib/api/queueStatus';

import { adminSandboxHref } from '../adminLinks';
import { queueNoticeText } from '../AdminQueueNotice';
import { listed } from '../settings/catalogue';
import { settingHref } from '../settings/subjects';
import { number } from '../shared';
import { namesOf, saidOnce, type AttentionItem } from './attentionItem';
import { AUDIT_HREF, failedTurnsHref, PENDING_HREF, spanSince } from './present';
import { checkRow } from './security';
import { poolItems, serverItems } from './serverAttention';
import type { OverviewServers } from './servers';

/** What each answer the lines are made from holds; null while it is unread. */
export interface AttentionReads {
  queue: AdminQueueStatus | null;
  overview: AdminOverview | null;
  servers: OverviewServers | null;
  operations: ComputeOperation[] | null;
  pool: CloudLabAutoscalingSnapshot | null;
  security: AdminSecurityChecks | null;
  settings: Configuration | null;
  audit: Pick<AdminAuditLogResponse, 'write_failures'> | null;
}

const SETTINGS_HREF = '/admin/settings';

const LEADS: Record<string, string> = {
  queued_for_server_update: 'Some turns are not starting',
  queued_for_removed_host: 'Some turns are not starting',
  queue_health_unavailable: 'It is not known whether turns are starting',
};

function queueItems(queue: AdminQueueStatus): AttentionItem[] {
  const notice = queueNoticeText(queue);
  if (!notice) return [];
  return [
    {
      key: 'queue',
      tone: 'error',
      text: LEADS[queue.alarm] ?? 'Turns are not starting',
      detail: notice.text,
      action: notice.href.startsWith(SETTINGS_HREF) ? 'Set up' : 'Open',
      href: notice.href,
    },
  ];
}

/** What is known, as one line: "Ada Marsh, Ben Holt · the first has waited 3 days". */
function joined(...known: (string | null)[]): string | undefined {
  const line = known.filter(Boolean).join(' · ');
  return line ? line.charAt(0).toUpperCase() + line.slice(1) : undefined;
}

function waitingItems(
  { pending_applications: pending }: AdminOverview,
  now: number,
): AttentionItem[] {
  if (pending.count === 0) return [];
  const waited = spanSince(pending.oldest_submitted_at, now);
  const one = pending.count === 1;
  const names = pending.names?.length ? namesOf(pending.names, pending.count) : null;
  const applied = timeTitle(pending.oldest_submitted_at);
  return [
    {
      key: 'people',
      tone: 'info',
      text: `${number(pending.count)} ${one ? 'person is' : 'people are'} waiting for approval`,
      detail: joined(names, waited && `${one ? 'has' : 'the first has'} waited ${waited}`),
      hint: applied ? `${one ? 'Applied' : 'The first applied'} ${saidOnce(applied)}` : undefined,
      action: 'Review',
      href: PENDING_HREF,
    },
  ];
}

/** "2 of them on maple". One of several says nothing about the server. */
function whereMost(
  { count, most_on: most }: AdminOverview['failed_turns'],
  servers: OverviewServers | null,
): string | undefined {
  if (!most) return undefined;
  const name = servers?.names.get(most.host)?.name ?? most.name;
  if (most.count === count) return `${count === 1 ? 'On' : 'All on'} ${name}`;
  return most.count > 1 ? `${number(most.count)} of them on ${name}` : undefined;
}

function failedItems(
  { failed_turns: failed }: AdminOverview,
  servers: OverviewServers | null,
): AttentionItem[] {
  if (failed.count === 0) return [];
  return [
    {
      key: 'failed-turns',
      tone: 'error',
      text: `${number(failed.count)} ${failed.count === 1 ? 'turn' : 'turns'} failed in the last 24 hours`,
      detail: whereMost(failed, servers),
      hint: `Turns created from ${saidOnce(windowTitle(failed))}`,
      action: 'Open',
      href: failedTurnsHref(failed),
    },
  ];
}

function failedCheckItem(check: SecurityCheck, generatedAt: string, now: number): AttentionItem {
  const { title, line, fixes } = checkRow(check, generatedAt, now);
  const [fix] = fixes;
  return {
    key: `security:${check.id}`,
    tone: 'error',
    text: `Security check failed: ${title}`,
    detail: line,
    action: fix.external ? 'Open' : 'Set up',
    href: fix.href,
    external: fix.external,
  };
}

/** The other warnings may be intended, such as open sign-up. Security has them all. */
function securityItems(security: AdminSecurityChecks, now: number): AttentionItem[] {
  return security.checks.flatMap((check): AttentionItem[] => {
    if (check.status === 'failed') return [failedCheckItem(check, security.generated_at, now)];
    if (check.id !== 'alert_webhook' || check.status === 'passed') return [];
    return [
      {
        key: 'alert-webhook',
        tone: 'warning',
        text: 'No alert webhook',
        action: 'Set up',
        href: settingHref(check.setting),
      },
    ];
  });
}

/** `queue` already says that no turn starts without the key of `execution`. */
function setupItems({ setup }: Configuration, queue: AdminQueueStatus | null): AttentionItem[] {
  if (!setup?.required) return [];
  const said = queue?.alarm === 'execution_unconfigured' ? 'execution' : null;
  const items = setup.groups
    .filter((group) => group.needs_setup && group.key !== said)
    .map((group): AttentionItem => {
      const [first] = group.missing;
      return {
        key: `setup:${group.key}`,
        tone: 'warning',
        text: `Not set up: ${group.label}`,
        detail: first ? `Missing: ${listed(group.missing.map(({ label }) => label))}` : undefined,
        action: 'Set up',
        href: first ? settingHref(first.key) : SETTINGS_HREF,
      };
    });
  if (setup.bootstrap_missing.length > 0) {
    items.push({
      key: 'setup:bootstrap',
      tone: 'warning',
      text: `Not set up: ${listed(setup.bootstrap_missing.map(({ label }) => label))}`,
      action: 'Set up',
      href: SETTINGS_HREF,
    });
  }
  return items;
}

/** The server names the oldest few. A line below them counts the rest, which come up in turn. */
function deletionItems(
  { count, oldest }: NonNullable<AdminOverview['unfinished_deletions']>,
  now: number,
): AttentionItem[] {
  const items: AttentionItem[] = oldest.map(({ sandbox_id: id, requested_at: requested }) => ({
    key: `deletion:${id}`,
    tone: 'warning',
    text: 'A sandbox deletion has not finished',
    detail: `${id} · requested ${spanSince(requested, now)} ago`,
    action: 'Open',
    href: adminSandboxHref(id),
    opens: id,
  }));
  const more = count - oldest.length;
  if (more > 0) {
    items.push({
      key: 'deletions',
      tone: 'warning',
      text: `${number(more)} more sandbox ${more === 1 ? 'deletion has' : 'deletions have'} not finished`,
    });
  }
  return items;
}

function lostWriteItems({ write_failures: lost }: NonNullable<AttentionReads['audit']>) {
  if (lost.count === 0) return [];
  const item: AttentionItem = {
    key: 'audit',
    tone: 'warning',
    text: `${number(lost.count)} ${lost.count === 1 ? 'action is' : 'actions are'} missing from the audit log`,
    detail: 'In the last 7 days',
    action: 'Open',
    href: AUDIT_HREF,
  };
  return [item];
}

const SERIOUS = { info: 0, error: 1, warning: 2 };

/**
 * The lines for what has been read so far. After turns that do not start come the people who wait
 * for an answer, then what is broken, then what will be.
 */
export function attentionItems(read: AttentionReads, now: number = Date.now()): AttentionItem[] {
  const { queue, overview, servers, pool, security, settings, audit } = read;
  const operations = read.operations ?? [];
  const items = [
    ...(overview ? waitingItems(overview, now) : []),
    ...(servers ? serverItems(servers, { operations, pool, now }) : []),
    ...(pool ? poolItems(pool, servers, { operations, now }) : []),
    ...(overview ? failedItems(overview, servers) : []),
    ...(security ? securityItems(security, now) : []),
    ...(settings ? setupItems(settings, queue) : []),
    ...(overview?.unfinished_deletions ? deletionItems(overview.unfinished_deletions, now) : []),
    ...(audit ? lostWriteItems(audit) : []),
  ];
  return [
    ...(queue ? queueItems(queue) : []),
    ...items.sort((one, two) => SERIOUS[one.tone] - SERIOUS[two.tone]),
  ];
}
