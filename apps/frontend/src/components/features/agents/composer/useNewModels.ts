'use client';

import { useCallback, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { KeptModelOffer } from '@/lib/api/modelConnections';
import {
  newModels,
  offersShown,
  rememberSetAside,
  setAsideModels,
  type AddedModel,
} from '@/components/features/agents/models/newModels';
import { useKeptModels } from '@/components/features/agents/models/useKeptModels';

/** Marks the new models' section, for the panel to find and go to. */
export const NEW_MODELS_SECTION = 'data-new-models-section';

/**
 * New models the deployment's sign-in provider keeps for this service, for the new task's run
 * settings. Seen ones are remembered in this browser; the panel keeps listing the ones seen on this
 * visit until the page is left. `hidden` reads nothing: the agent then runs on its owner's own
 * plan.
 */
export function useNewModels(config: AgentConfigApi | null, hidden: boolean) {
  const { offers } = useKeptModels(
    !hidden && config?.model_connections_enabled === true && config.kept_models,
  );
  const [seen, setSeen] = useState<string[]>(setAsideModels);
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

  const markSeen = useCallback((models: readonly string[]) => {
    // What another tab remembered meanwhile is kept too.
    const stored = setAsideModels();
    const more = models.filter((model) => !stored.includes(model));
    if (more.length) rememberSetAside([...stored, ...more]);
    setSeen((current) =>
      models.every((model) => current.includes(model))
        ? current
        : [...new Set([...current, ...stored, ...models])],
    );
    setFresh((current) =>
      models.every((model) => current.includes(model))
        ? current
        : [...new Set([...current, ...models])],
    );
  }, []);

  const offered = offers.flatMap((offer) => offer.models);
  const listed: KeptModelOffer[] = offersShown(
    offers,
    offered.filter((model) => seen.includes(model) && !fresh.includes(model)),
    counted,
  );
  const onAdded = useCallback(
    (connection: string, model: string) => {
      markSeen([model]);
      setAdded((current) => [...current, { connection, model }]);
    },
    [markSeen],
  );

  return {
    /** How many new models have not been seen; the chip shows its dot while any has not. */
    unseen: unseen.length,
    offers: listed,
    onAdded,
    markSeen,
  };
}

export type NewModels = ReturnType<typeof useNewModels>;
