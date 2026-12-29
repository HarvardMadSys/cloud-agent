'use client';

import { useEffect, useRef, type RefObject } from 'react';
import type { KeptModelOffer } from '@/lib/api/modelConnections';
import { NEW_MODELS_ANCHOR } from '@/lib/navigation';

/** Where this browser remembers the offered models its owner has seen in the composer. */
export const DISMISSED_KEPT_MODELS = 'agents.kept-models.dismissed';
/** At most this many are remembered; the oldest go first. */
const REMEMBERED = 200;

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

/** The offered models this browser has not seen, each once. */
export function newModels(
  offers: readonly KeptModelOffer[],
  setAside: readonly string[],
): string[] {
  return [...new Set(offers.flatMap((offer) => offer.models))].filter(
    (model) => !setAside.includes(model),
  );
}

export interface AddedModel {
  connection: string;
  model: string;
}

/**
 * What the composer's run settings offer: each connection's models, less those set aside and those
 * added whose offer has not been re-read, which take room on their connection.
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
/** Owner input that ends the wait. */
const INPUT = ['wheel', 'touchmove', 'keydown', 'pointerdown'] as const;

/**
 * Where the address names the new models, scroll to the first offered ones once they are drawn.
 * The owner's first scroll, key or press ends the wait, so a slow answer never moves the page
 * under them.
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

  // After every render: the offers arrive in one.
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
