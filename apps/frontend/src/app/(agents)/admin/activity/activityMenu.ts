import type { RowMenuItem } from '@/components/ui/RowMenu';
import { conversationHref, type AdminConversationMatch } from '@/lib/api/adminConversations';
import type { AdminRun, AdminRunFilters } from '@/lib/api/adminRuns';

import { adminUserHref } from '../adminLinks';
import { serverHref } from '../serverName';

/** What a row's menu does with the list. */
export interface RowActs {
  /** What the list is held to, with the window it is of. */
  filters: AdminRunFilters;
  change: (change: Partial<AdminRunFilters>) => void;
  /** The name of each host's server. */
  servers: ReadonlyMap<string, string>;
}

/** Holds the list to a value of the row or, where it is held to it, no longer. */
function only(
  key: 'user_id' | 'runtime' | 'host',
  what: string,
  value: string,
  { filters, change }: RowActs,
  named?: string,
): RowMenuItem {
  if (filters[key] === value) {
    return { label: `Show every ${what}`, onSelect: () => change({ [key]: undefined }) };
  }
  const label = named ? `Show only ${named}` : `Show only this ${what}`;
  return { label, onSelect: () => change({ [key]: value }) };
}

export function taskMenu(task: AdminConversationMatch, acts: RowActs): RowMenuItem[] {
  return [
    only('user_id', 'user', task.user_id, acts),
    only('runtime', 'agent', task.latest_runtime, acts),
    { label: 'Open user', separated: true, href: adminUserHref(task.user_id) },
  ];
}

/** The pages that a turn's own page leads to, and the filters by the same things. */
export function turnMenu(run: AdminRun, acts: RowActs): RowMenuItem[] {
  const { user_id, thread_id, hosts } = run;
  // A turn that moved is on more than one, which only their names tell apart.
  const several = hosts.length > 1;
  const names = hosts.map((host) => acts.servers.get(host) ?? host);
  const nameOf = (host: string, at: number) =>
    names.indexOf(names[at]) === names.lastIndexOf(names[at]) ? names[at] : host;
  const items: RowMenuItem[] = [
    only('user_id', 'user', user_id, acts),
    only('runtime', 'agent', run.runtime, acts),
    ...hosts.map((host, at) =>
      only('host', 'server', host, acts, several ? nameOf(host, at) : undefined),
    ),
    { label: 'Open user', separated: true, href: adminUserHref(user_id) },
  ];
  if (thread_id) {
    items.push({ label: 'Open task', href: conversationHref(thread_id, acts.filters) });
  }
  hosts.forEach((host, at) => {
    items.push({
      label: several ? `Open ${nameOf(host, at)}` : 'Open server',
      href: serverHref(host),
    });
  });
  return items;
}
