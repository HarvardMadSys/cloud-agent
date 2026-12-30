'use client';

import { useMemo } from 'react';

import type { ServerName } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { computeConnections } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import { recordNames, type RecordNames } from './recordNames';

/** The page's own reads say so. */
const ignoreDenied = () => {};

/** The servers of a page beside the cloud accounts and SSH keys, which this reads. */
export function useRecordNames(servers: ReadonlyMap<string, ServerName>): RecordNames {
  const { data } = useAdminRead(useAdminView(computeConnections), 0, ignoreDenied);
  return useMemo(() => recordNames(servers, data?.connections ?? []), [servers, data]);
}
