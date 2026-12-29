import type { RowMenuItem } from '@/components/ui/RowMenu';
import { conversationHref, type AdminConversationMatch } from '@/lib/api/adminConversations';
import type { AdminRun, AdminRunFilters } from '@/lib/api/adminRuns';

import { adminUserHref } from '../adminLinks';
import { serverHref } from '../serverName';

/** What a row's menu does with the list and with the browser. */
export interface RowActs {
  /** What the list is held to, with the window it is of. */
  filters: AdminRunFilters;
  change: (change: Partial<AdminRunFilters>) => void;
  /** Opens a page of the console. */
  open: (href: string) => void;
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
    { label: 'Open user', separated: true, onSelect: () => acts.open(adminUserHref(task.user_id)) },
  ];
}

/** The pages that a turn's own page leads to, and the filters by the same things. */
export function turnMenu(run: AdminRun, acts: RowActs): RowMenuItem[] {
  const { user_id, thread_id, hosts } = run;
  // A turn that moved is on more than one, which only their names tell apart.
  const several = hosts.length > 1;
  const items: RowMenuItem[] = [
    only('user_id', 'user', user_id, acts),
    only('runtime', 'agent', run.runtime, acts),
    ...hosts.map((host) => only('host', 'server', host, acts, several ? host : undefined)),
    { label: 'Open user', separated: true, onSelect: () => acts.open(adminUserHref(user_id)) },
  ];
  if (thread_id) {
    const href = conversationHref(thread_id, acts.filters);
    items.push({ label: 'Open task', onSelect: () => acts.open(href) });
  }
  for (const host of hosts) {
    const label = several ? `Open ${host}` : 'Open server';
    items.push({ label, onSelect: () => acts.open(serverHref(host)) });
  }
  return items;
}
