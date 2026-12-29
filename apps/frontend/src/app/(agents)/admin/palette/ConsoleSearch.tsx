'use client';

import { useMemo } from 'react';

import { Palette, type PaletteGroup } from '@/components/features/admin/palette/Palette';
import type { PaletteFrameProps } from '@/components/features/admin/palette/PaletteFrame';

import { useAdminView, useBothViews } from '../adminKept';
import { words } from '../hosts/operationWords';
import { overviewServers } from '../overview/servers';
import { computeServers, runnerPool } from '../reads/servers';
import { configuration } from '../reads/settings';
import { moveInSettings } from '../settings/moveInSettings';
import { useAdminRead } from '../useAdminRead';
import { bestFirst } from './bestFirst';
import { pagesFound } from './pagesFound';
import { settingsIn } from './settingsFound';
import { USERS_FROM, useUsersFound } from './useUsersFound';

/** The page under the search has reads of its own, which say so. */
const ignoreDenied = () => {};

/** The settings, from the last answer at once and from a new one as the search opens. */
function useSettingsFound(asked: string): Pick<PaletteGroup, 'items' | 'failed'> {
  const { data, error } = useAdminRead(useAdminView(configuration), 0, ignoreDenied);
  const find = useMemo(() => data && settingsIn(data), [data]);
  return {
    items: useMemo(() => find && find(asked), [find, asked]),
    failed: find ? null : error && `Could not read the settings: ${error}`,
  };
}

/** The servers, by name, host ID or status, read as the settings are. */
function useServersFound(asked: string): Pick<PaletteGroup, 'items' | 'failed'> {
  const view = useBothViews(useAdminView(computeServers), useAdminView(runnerPool));
  const { data, error } = useAdminRead(view, 0, ignoreDenied);
  const servers = useMemo(
    () =>
      data &&
      overviewServers(...data).list.map(({ key, name, status, href }) => ({
        item: { label: name, href, kind: words(status) },
        names: [name],
        words: [key, status],
      })),
    [data],
  );
  return {
    items: servers && bestFirst(servers, asked),
    failed: servers ? null : error && `Could not read the servers: ${error}`,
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
  // Last, because their answer comes after the words.
  if (asked.length >= USERS_FROM) groups.push({ key: 'users', name: 'Users', ...users });
  return <Palette {...frame} groups={groups} follow={moveInSettings} />;
}
