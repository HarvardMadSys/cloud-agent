'use client';

import { useMemo } from 'react';

import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useNamesFor } from '../audit/useRecordNames';
import type { ServerChoices } from './catalogue';
import { connectionsIn } from './recorded';

const NONE: SettingChange[] = [];

/** What the servers, cloud accounts and SSH keys are called that `changes` have the IDs of. */
export function useRecordedNames(
  /** The same array while it has the same ones. */
  changes: SettingChange[] = NONE,
  { names }: Pick<ServerChoices, 'names'>,
) {
  const servers = useMemo(
    () => new Map([...names].map(([host, name]) => [host, { name }])),
    [names],
  );
  const ids = useMemo(() => connectionsIn(changes), [changes]);
  return useNamesFor(servers, ids, { enabled: ids.length > 0 });
}
