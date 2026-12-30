'use client';

import { useRef } from 'react';

import { useAdminView } from '../../adminKept';
import { serverSetup } from '../../reads/serverSetup';
import { usePartRead } from '../../useAdminRead';

/**
 * What new servers are made with: the accounts, the keys and the setup. It is read while the
 * settings of new servers are `shown`, and kept while others are. Another `revision` of these may
 * ask for another setup.
 */
export function useServerSetup(
  shown: boolean,
  revision: number | undefined,
  onDenied: (cause: unknown) => void,
) {
  // The first one that is known is no change.
  const first = useRef(revision);
  first.current ??= revision;
  const changes = (revision ?? 0) - (first.current ?? 0);
  return usePartRead(useAdminView(serverSetup), changes, onDenied, shown);
}

export type SetupRead = ReturnType<typeof useServerSetup>;
