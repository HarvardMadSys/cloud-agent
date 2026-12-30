import type { ReactNode, Ref } from 'react';

import { Bone } from '@/components/ui/Bone';
import { Stat } from '@/components/ui/StatStrip';
import type { AdminOverview } from '@/lib/api/adminOverview';

import { EMPTY_VALUE } from './console';
import type { ServerSummary } from './hosts/serverStatus';
import { isOnline } from './overview/present';
import { number } from './shared';
import type { PartRead } from './useAdminRead';

export interface Shown {
  value: ReactNode;
  unit?: string;
  note?: string;
  title?: string;
  /** The value is a phrase and no number. */
  words?: boolean;
}

export const NO_READING = {
  value: <span className={EMPTY_VALUE}>—</span>,
  note: 'No reading',
};

/**
 * One figure of a page's strip and the list behind it, if there is another page for that. Its place
 * is the same while its read is still coming. `onOpen` opens more about it over the page, also why
 * it could not be read.
 */
export function Figure<T>({
  label,
  href,
  onOpen,
  opener,
  read,
  children,
}: {
  label: string;
  href?: string;
  onOpen?: () => void;
  /** The button of `onOpen`. */
  opener?: Ref<HTMLButtonElement>;
  read: PartRead<T>;
  children: (data: T) => Shown;
}) {
  if (read.data !== null)
    return <Stat {...{ label, href, onOpen, opener }} {...children(read.data)} />;
  if (read.error !== null) return <Stat {...{ label, onOpen, opener }} {...NO_READING} />;
  return (
    <Stat
      label={label}
      value={
        <span className="flex h-7 items-center">
          <Bone className="h-5 w-16" />
        </span>
      }
      note={
        <span className="flex h-5 items-center">
          <Bone className="h-3 w-20" />
        </span>
      }
    />
  );
}

/** "1 paused, 1 offline". */
function serversNote(servers: ServerSummary[]): string {
  if (servers.length === 0) return 'None added';
  const others = new Map<string, number>();
  for (const server of servers) {
    if (isOnline(server)) continue;
    const status = server.status.replace(/ · .*/, '').toLowerCase();
    others.set(status, (others.get(status) ?? 0) + 1);
  }
  if (others.size === 0) return 'None offline';
  return [...others].map(([status, count]) => `${number(count)} ${status}`).join(', ');
}

export function serversOnline(servers: ServerSummary[]): Shown {
  return {
    value: number(servers.filter(isOnline).length),
    unit: `of ${number(servers.length)}`,
    note: serversNote(servers),
  };
}

/** The turns now, of those the servers run at once if that is known. */
export function turnsNow(turns: AdminOverview['turns'], atOnce: number | null): Shown {
  // The release before this one left them out.
  if (!turns) return NO_READING;
  const { running, waiting } = turns;
  return {
    value: number(running),
    unit: atOnce === null ? undefined : `of ${number(atOnce)}`,
    note: waiting === 0 ? 'None waiting' : `${number(waiting)} waiting`,
  };
}
