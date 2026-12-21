'use client';

import { useCallback, useEffect, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { KeptModelOffer } from '@/lib/api/modelConnections';
import {
  newModels,
  offersShown,
  rememberSetAside,
  setAsideModels,
  type AddedModel,
} from '@/components/features/settings/newModels';
import { useKeptModels } from '@/components/features/settings/useKeptModels';

/**
 * New models the deployment's sign-in provider keeps for this service, for the
 * new task's run settings (`newModels`): a dot on the chip while some are
 * unseen, and the models themselves in the panel, each marked New with an Add.
 *
 * Opening the panel sees them: they are remembered in this browser, as Not
 * now on the old line under the composer remembered them, so the dot goes and
 * Settings → Models no longer marks them New. The panel keeps listing the
 * ones seen on this visit until the page is left; after that they are offered
 * in Settings → Models alone. `hidden` reads nothing: the agent then runs on
 * its owner's own plan, not on a connection.
 */
export function useNewModels(config: AgentConfigApi | null, hidden: boolean, open: boolean) {
  const offers = useKeptModels(
    !hidden && config?.model_connections_enabled === true && config.kept_models,
  );
  const [seen, setSeen] = useState<string[]>(setAsideModels);
  // Seen on this visit, so the panel goes on listing them.
  const [fresh, setFresh] = useState<string[]>([]);
  // Models added from the panel, until the offers are read again without them.
  const [added, setAdded] = useState<AddedModel[]>([]);
  const counted = added.filter((item) =>
    offers.some(
      (offer) => offer.connection_id === item.connection && offer.models.includes(item.model),
    ),
  );
  if (counted.length !== added.length) setAdded(counted);
  const unseen = newModels(offersShown(offers, seen, counted), []);
  const unseenKey = unseen.join('\n');

  useEffect(() => {
    if (!open || !unseenKey) return;
    const models = unseenKey.split('\n');
    // What another tab remembered meanwhile is kept too.
    const next = [...new Set([...setAsideModels(), ...models])];
    rememberSetAside(next);
    setSeen(next);
    setFresh((current) => [...new Set([...current, ...models])]);
  }, [open, unseenKey]);

  const offered = offers.flatMap((offer) => offer.models);
  const listed: KeptModelOffer[] = offersShown(
    offers,
    offered.filter((model) => !fresh.includes(model)),
    counted,
  );
  const onAdded = useCallback((connection: string, model: string) => {
    setAdded((current) => [...current, { connection, model }]);
  }, []);

  return {
    /** Whether the chip shows its dot: some new model has not been seen. */
    unseen: unseen.length > 0,
    /** What the panel lists, each marked New. */
    offers: listed,
    onAdded,
  };
}

export type NewModels = ReturnType<typeof useNewModels>;
