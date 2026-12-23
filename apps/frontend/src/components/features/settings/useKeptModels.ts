'use client';

import { useEffect, useState } from 'react';
import { listKeptModels, type KeptModelOffer } from '@/lib/api/modelConnections';
import { onModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { keepModelAnswer, lastModelAnswer, modelConnectionChanges } from './lastModelAnswers';

const NONE: KeptModelOffer[] = [];

/**
 * What the deployment's sign-in provider offers the owner's connections: read while `active`, and
 * again whenever those change in any tab. With an `account`, the last answer read for it is given
 * until the first one here. `answered` says whether there is any. A failed read is silent.
 */
export function useKeptModels(
  active: boolean,
  account?: string,
): { offers: KeptModelOffer[]; answered: boolean } {
  const [read, setRead] = useState(() => ({
    account,
    offers: lastModelAnswer('kept-models', account),
  }));
  const [version, setVersion] = useState(0);

  useEffect(() => onModelConnectionsChanged(() => setVersion((value) => value + 1)), []);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const sentAt = modelConnectionChanges();
    listKeptModels(controller.signal)
      .then((offers) => {
        if (controller.signal.aborted || sentAt !== modelConnectionChanges()) return;
        keepModelAnswer('kept-models', account, offers);
        setRead({ account, offers });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setRead((current) =>
          current.account === account && current.offers ? current : { account, offers: NONE },
        );
      });
    return () => controller.abort();
  }, [active, version, account]);

  const offers = active && read.account === account ? read.offers : null;
  return { offers: offers ?? NONE, answered: offers !== null };
}
