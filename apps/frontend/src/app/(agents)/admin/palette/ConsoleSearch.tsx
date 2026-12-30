'use client';

import { useMemo } from 'react';

import {
  Palette,
  type PaletteGroup,
  type PaletteItem,
} from '@/components/features/admin/palette/Palette';
import type { PaletteFrameProps } from '@/components/features/admin/palette/PaletteFrame';

import { useAdminView, useBothViews } from '../adminKept';
import { words } from '../hosts/operationWords';
import { overviewServers } from '../overview/servers';
import { computeServers, runnerPool } from '../reads/servers';
import { configuration } from '../reads/settings';
import { moveInSettings } from '../settings/moveInSettings';
import { valueOnScreen } from '../settings/valuesOnScreen';
import { useAdminRead } from '../useAdminRead';
import { bestFirst, isNamed } from './bestFirst';
import { pagesFound } from './pagesFound';
import { settingsIn } from './settingsFound';
import { USERS_FROM, useUsersFound } from './useUsersFound';

/** Whether what is typed begins a name of the first of `items`. */
const namedIn = (items: PaletteItem[] | null | undefined, asked: string) =>
  Boolean(items?.length) && isNamed([items![0].label, items![0].former], asked);

/** The page under the search has reads of its own, which say so. */
const ignoreDenied = () => {};

type FoundIn = Omit<PaletteGroup, 'key' | 'name'>;

/** How far a read of `what` has come. A failed one leaves the last answer to search. */
const stateOf = (
  what: string,
  { data, error, loading }: { data: unknown; error: string | null; loading: boolean },
) => ({
  reading: loading,
  failed: error && `Could not ${data ? 'refresh' : 'read'} the ${what}: ${error}`,
});

/** The settings, from the last answer at once and from a new one as the search opens. */
function useSettingsFound(asked: string): FoundIn {
  const read = useAdminRead(useAdminView(configuration), 0, ignoreDenied);
  const { data } = read;
  const find = useMemo(() => data && settingsIn(data, valueOnScreen), [data]);
  return {
    items: useMemo(() => find && find(asked), [find, asked]),
    ...stateOf('settings', read),
  };
}

/** The servers, by status and by what the Servers page finds them by, read as the settings are. */
function useServersFound(asked: string): FoundIn {
  const view = useBothViews(useAdminView(computeServers), useAdminView(runnerPool));
  const read = useAdminRead(view, 0, ignoreDenied);
  const { data } = read;
  const servers = useMemo(
    () =>
      data &&
      overviewServers(...data).list.map(({ key, name, status, href, words: ids }) => ({
        item: { label: name, href, state: words(status) },
        names: [name],
        words: [key, status, ids],
      })),
    [data],
  );
  return {
    items: servers && bestFirst(servers, asked),
    ...stateOf('servers', read),
  };
}

/** The search of the console: its pages, the settings, the servers and the users. */
export function ConsoleSearch(frame: PaletteFrameProps) {
  const asked = frame.query.trim();
  const settings = useSettingsFound(asked);
  const servers = useServersFound(asked);
  const users = useUsersFound(asked);
  const groups: PaletteGroup[] = [{ key: 'pages', name: 'Pages', items: pagesFound(asked) }];
  if (asked) {
    groups.push(
      { key: 'settings', name: 'Settings', ...settings },
      { key: 'servers', name: 'Servers', ...servers },
    );
  }
  for (const group of groups) group.named = namedIn(group.items, asked);
  // Last, because their answer comes after the words.
  if (asked.length >= USERS_FROM) groups.push({ key: 'users', name: 'Users', ...users });
  return <Palette {...frame} groups={groups} follow={moveInSettings} />;
}
