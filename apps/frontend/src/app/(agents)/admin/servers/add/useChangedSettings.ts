import { useState } from 'react';

import { changedKeys, type ServerOffer } from './serverOffer';

/**
 * Which settings are others than when this server could first be added with them. `accept` is the
 * press that takes them as they are shown.
 */
export function useChangedSettings(offer: ServerOffer | null, observeOnly: boolean) {
  const [seen, setSeen] = useState<{ of: string; settings: ServerOffer['settings'] } | null>(null);
  const of = offer ? `${offer.provider.id} ${offer.mode} ${observeOnly}` : '';
  const own = seen?.of === of ? seen : null;
  if (offer && !offer.blocked && !own) setSeen({ of, settings: offer.settings });
  return {
    changed: offer && own ? changedKeys(own.settings, offer.settings) : [],
    accept: () => offer && setSeen({ of, settings: offer.settings }),
  };
}
