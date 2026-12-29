'use client';

import { useEffect } from 'react';
import { useRead } from '@/components/providers/useRead';
import type { KeptModelOffer } from '@/lib/api/modelConnections';
import { onModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { keptModels } from './lastModelAnswers';

const NONE: KeptModelOffer[] = [];

/**
 * What the deployment's sign-in provider offers the owner's connections: read while `active`, and
 * again whenever those change in any tab. `answered` says whether there is any answer. A failed
 * read is silent.
 */
export function useKeptModels(active: boolean): { offers: KeptModelOffer[]; answered: boolean } {
  const { data, loading, refresh } = useRead(keptModels, [], { active });
  useEffect(
    () => (active ? onModelConnectionsChanged(() => void refresh()) : undefined),
    [active, refresh],
  );
  return { offers: (active && data) || NONE, answered: active && !loading };
}
