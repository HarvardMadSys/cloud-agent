'use client';

import { useEffect, useState } from 'react';
import { listKeptModels, type KeptModelOffer } from '@/lib/api/modelConnections';
import { MODEL_CONNECTIONS_CHANGED } from '../agents/composer/modelConnectionEvents';

const NONE: KeptModelOffer[] = [];

/**
 * What the deployment's sign-in provider offers the owner's connections: read while `active`, and
 * again whenever those change in any tab. A failed read is silent.
 */
export function useKeptModels(active: boolean): KeptModelOffer[] {
  const [offers, setOffers] = useState<KeptModelOffer[]>(NONE);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const changed = () => setVersion((value) => value + 1);
    const storage = (event: StorageEvent) => {
      if (event.key === MODEL_CONNECTIONS_CHANGED) changed();
    };
    window.addEventListener(MODEL_CONNECTIONS_CHANGED, changed);
    window.addEventListener('storage', storage);
    return () => {
      window.removeEventListener(MODEL_CONNECTIONS_CHANGED, changed);
      window.removeEventListener('storage', storage);
    };
  }, []);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    listKeptModels(controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setOffers(value);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [active, version]);

  return active ? offers : NONE;
}
