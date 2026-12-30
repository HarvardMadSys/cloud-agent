import { useEffect, type ReactNode, type Ref } from 'react';

import { Bone } from '@/components/ui/Bone';
import { BoneLines } from '@/components/ui/BoneLines';
import { Stat } from '@/components/ui/StatStrip';
import type { AdminOverview } from '@/lib/api/adminOverview';
import { browserSetting } from '@/lib/storedSetting';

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
  noteBefore = '',
  children,
}: {
  label: string;
  href?: string;
  onOpen?: () => void;
  /** The button of `onOpen`. */
  opener?: Ref<HTMLButtonElement>;
  read: PartRead<T>;
  /** The note that it had last time, whose lines are kept free while it is read. */
  noteBefore?: string;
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
        noteBefore ? (
          <BoneLines>{noteBefore}</BoneLines>
        ) : (
          <span className="flex h-5 items-center">
            <Bone className="h-3 w-20" />
          </span>
        )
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

const useServersNote = browserSetting<string>(
  'agents.admin.servers.note',
  (saved) => saved ?? '',
  (note) => note,
);

/**
 * How many servers are online, and how the others stand. That takes two lines or more where they
 * are in many states, so this browser keeps the note for the next time that it waits for them.
 */
export function ServersFigure({
  read,
  ...figure
}: {
  label: string;
  href?: string;
  read: PartRead<ServerSummary[]>;
}) {
  const [noteBefore, keep] = useServersNote();
  const note = read.data && serversNote(read.data);
  useEffect(() => {
    if (note !== null && note !== noteBefore) keep(note);
  }, [keep, note, noteBefore]);
  return (
    <Figure {...figure} {...{ read, noteBefore }}>
      {serversOnline}
    </Figure>
  );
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
