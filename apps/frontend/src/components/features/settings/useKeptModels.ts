'use client';

import { useEffect, useState } from 'react';
import { listKeptModels, type KeptModelOffer } from '@/lib/api/modelConnections';
import { MODEL_CONNECTIONS_CHANGED } from '../agents/composer/modelConnectionEvents';

const NONE: KeptModelOffer[] = [];

/**
 * What the deployment's sign-in provider keeps for this service that the
 * owner's connections could add: read while `active`, and again whenever the
 * owner's connections change, in this tab or another. An offer is a
 * convenience, so a read that fails changes nothing and says nothing.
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
      .catch(() => {
        // Nothing to offer is not worth a message.
      });
    return () => controller.abort();
  }, [active, version]);

  return active ? offers : NONE;
}
