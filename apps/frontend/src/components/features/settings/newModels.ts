'use client';

import { useEffect, useRef, type RefObject } from 'react';
import type { KeptModelOffer } from '@/lib/api/modelConnections';
import { NEW_MODELS_ANCHOR } from './navigation';

/** Where this browser remembers the offered models its owner has seen in the composer. */
export const DISMISSED_KEPT_MODELS = 'agents.kept-models.dismissed';
/** At most this many are remembered; the oldest go first. */
const REMEMBERED = 200;

/**
 * The offered models the owner has seen in this browser, in the new task's
 * run settings (`useNewModels`), or set aside before with the line that
 * panel replaced.
 */
export function setAsideModels(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED_KEPT_MODELS) ?? '[]');
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

export function rememberSetAside(models: string[]) {
  try {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(models.slice(-REMEMBERED)));
  } catch {
    // Without storage the choice lasts as long as the page.
  }
}

/**
 * The new models: each model the provider keeps for this service that one of
 * the owner's connections could add (the server leaves out any a connection
 * already lists), and that this browser has not seen (`setAsideModels`). One
 * model offered for two connections is one new model. The composer's run
 * settings chip shows a dot for these, and Settings → Models marks them New.
 */
export function newModels(
  offers: readonly KeptModelOffer[],
  setAside: readonly string[],
): string[] {
  return [...new Set(offers.flatMap((offer) => offer.models))].filter(
    (model) => !setAside.includes(model),
  );
}

/** A model added from the composer's run settings, to the connection that offered it. */
export interface AddedModel {
  connection: string;
  model: string;
}

/**
 * What the composer's run settings offer: each connection's models, less
 * those set aside and those added there whose offer has not been read again
 * since. A model added there takes room on its connection, which the offer
 * counts once it is read again; it stays offered for the other connections
 * that list it.
 */
export function offersShown(
  offers: readonly KeptModelOffer[],
  setAside: readonly string[],
  added: readonly AddedModel[],
): KeptModelOffer[] {
  return offers
    .map((offer) => {
      const mine = added.filter(
        (item) => item.connection === offer.connection_id && offer.models.includes(item.model),
      );
      return {
        ...offer,
        models: offer.models.filter(
          (model) => !setAside.includes(model) && !mine.some((item) => item.model === model),
        ),
        room: offer.room - mine.length,
      };
    })
    .filter((offer) => offer.models.length > 0);
}

/** What the landing looks for: offered models with a new one first, else any. */
const TARGETS = ['[data-offered-models="new"]', '[data-offered-models]'];
/** What the owner does that ends the wait: the page is theirs from then on. */
const INPUT = ['wheel', 'touchmove', 'keydown', 'pointerdown'] as const;

/**
 * Where the address names the new models as the connections are first drawn,
 * scroll to the first connection's offered models in `container` once they
 * are. The offers are read after the connections, so they come later than
 * the section does. The wait ends at the first scroll, key or press of the
 * owner's, so a slow answer never moves the page under them. The composer's
 * run settings panel holds the one link here, and it is on another page.
 */
export function useNewModelsLanding(container: RefObject<HTMLElement>) {
  const waiting = useRef(false);

  useEffect(() => {
    waiting.current = window.location.hash === NEW_MODELS_ANCHOR;
    if (!waiting.current) return;
    const stop = () => {
      waiting.current = false;
    };
    for (const name of INPUT) window.addEventListener(name, stop, { capture: true, passive: true });
    return () => {
      for (const name of INPUT) window.removeEventListener(name, stop, { capture: true });
    };
  }, []);

  // After every render: the offers arrive in one, and the wait is cheap.
  useEffect(() => {
    if (!waiting.current) return;
    const target = TARGETS.map((selector) =>
      container.current?.querySelector<HTMLElement>(selector),
    ).find(Boolean);
    if (!target) return;
    waiting.current = false;
    target.scrollIntoView?.({ block: 'center' });
  });
}
