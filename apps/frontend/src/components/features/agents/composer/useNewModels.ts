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
} from '@/components/features/settings/newModels';
import { useKeptModels } from '@/components/features/settings/useKeptModels';

/**
 * New models the deployment's sign-in provider keeps for this service, for the
 * new task's run settings (`newModels`): a dot on the chip while some are
 * unseen, and the models themselves in the panel, each marked New with an Add.
 *
 * A model is seen once its row has been in view in the panel, its Add has
 * had focus, or it was added (`markSeen`, from `NewModelsSection`). Seen
 * models are remembered in this browser, as Not now on the old line under
 * the composer remembered them, so the dot goes once all are seen and
 * Settings → Models no longer marks them New. The panel keeps listing the
 * ones seen on this visit until the page is left; after that they are offered
 * in Settings → Models alone. `hidden` reads nothing: the agent then runs on
 * its owner's own plan, not on a connection.
 */
export function useNewModels(config: AgentConfigApi | null, hidden: boolean) {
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
    /** What the panel lists, each marked New: the new models, seen or not on this visit. */
    offers: listed,
    onAdded,
    markSeen,
  };
}

export type NewModels = ReturnType<typeof useNewModels>;
