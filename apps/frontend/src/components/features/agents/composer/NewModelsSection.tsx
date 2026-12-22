'use client';

import Link from 'next/link';
import { useEffect, useId, useMemo, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { addConnectionModel, type KeptModelOffer } from '@/lib/api/modelConnections';
import { NEW_MODELS_HREF } from '@/components/features/settings/navigation';
import { nearby, OfferedModels } from '@/components/features/settings/OfferedModels';
import { announceModelConnectionsChanged } from './modelConnectionEvents';

/** A model's Add, by `data-focus`: one model can be offered for two connections. */
const addKey = (connection: string, model: string) => `add:${connection}:${model}`;
const addName = (offer: KeptModelOffer, model: string) => addKey(offer.connection_id, model);

const isNew = () => true;

/** Marks the section, for the panel's Model heading to find and go to. */
export const NEW_MODELS_SECTION = 'data-new-models-section';

/** How much of a row's Add must be in view for its model to count as seen. */
const SEEN_SHARE = 0.5;

/**
 * Tell `onSeen` which models' rows come into view as the list they are in
 * scrolls. Without IntersectionObserver every row listed counts as seen once
 * drawn.
 */
function useRowsSeen(
  section: RefObject<HTMLElement>,
  modelOf: Map<string, string>,
  onSeen: (models: string[]) => void,
) {
  useEffect(() => {
    const adds = [...(section.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [])];
    const model = (element: Element) => modelOf.get((element as HTMLElement).dataset.focus ?? '');
    if (typeof IntersectionObserver !== 'function') {
      onSeen(adds.map(model).filter((name): name is string => Boolean(name)));
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        const shown = entries
          .filter((entry) => entry.isIntersecting && entry.intersectionRatio >= SEEN_SHARE)
          .map((entry) => model(entry.target))
          .filter((name): name is string => Boolean(name));
        if (shown.length) onSeen(shown);
      },
      { threshold: SEEN_SHARE },
    );
    for (const add of adds) observer.observe(add);
    return () => observer.disconnect();
  }, [section, modelOf, onSeen]);
}

/**
 * The new models (`useNewModels`) under the run settings panel's models, in
 * the same scrolling list: each marked New, under the connection it can be
 * added to, with an Add that does what Settings → Models' Add does, and what
 * adding one costs under them. A connection is named only when more than one
 * offers models, to tell their Adds apart. Beside the title, a link to the
 * same models in Settings → Models. The models to choose from come first, so
 * a short panel opens on them; the panel's Model heading says how many new
 * ones wait below and goes to them (`NEW_MODELS_SECTION`).
 *
 * A model counts as seen (`onSeen`) once its row has been in view, or its Add
 * has had focus, as a keyboard or screen reader reaches it. A model added
 * here joins the list above once the composer reads its connection again; its
 * Add goes, and the next one offered takes focus, else one before it.
 * Nothing renders while there is nothing new to offer.
 */
export function NewModelsSection({
  offers,
  onAdded,
  onSeen,
}: {
  offers: KeptModelOffer[];
  onAdded: (connection: string, model: string) => void;
  onSeen: (models: string[]) => void;
}) {
  const t = useT();
  const id = useId();
  const section = useRef<HTMLElement>(null);
  // The Adds to give focus to once the section is drawn without the one just
  // pressed: the first that can take it does. Focus moved elsewhere stays.
  const [refocus, setRefocus] = useState<string[] | null>(null);
  const offersKey = JSON.stringify(offers.map((offer) => [offer.connection_id, offer.models]));
  // Which model each Add adds, by its `data-focus`; new only when the offers change.
  const modelOf = useMemo(() => {
    const listed = JSON.parse(offersKey) as [string, string[]][];
    return new Map(
      listed.flatMap(([connection, models]) =>
        models.map((model) => [addKey(connection, model), model] as const),
      ),
    );
  }, [offersKey]);
  useRowsSeen(section, modelOf, onSeen);

  useEffect(() => {
    if (!refocus) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = [
      ...(section.current?.querySelectorAll<HTMLButtonElement>('[data-focus]:not(:disabled)') ??
        []),
    ];
    const target = refocus
      .map((name) => controls.find((control) => control.dataset.focus === name))
      .find(Boolean);
    (target ?? controls[0] ?? section.current?.querySelector<HTMLElement>('a[href]'))?.focus();
  }, [refocus]);

  if (!offers.length) return null;
  const named = offers.length > 1;
  const names = offers.flatMap((each) => each.models.map((name) => addName(each, name)));
  return (
    <section
      ref={section}
      aria-labelledby={`${id}-title`}
      // An Add reached from the keyboard or by a screen reader is seen.
      onFocus={(event) => {
        const model = modelOf.get((event.target as HTMLElement).dataset.focus ?? '');
        if (model) onSeen([model]);
      }}
      {...{ [NEW_MODELS_SECTION]: '' }}
      className="mt-1.5 border-t border-border px-2.5 pb-1.5"
    >
      <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-2 pb-1 pt-2">
        <h3
          id={`${id}-title`}
          className="shrink-0 text-[12px] font-medium leading-4 text-secondary"
        >
          {t('connections.kept.listTitle')}
        </h3>
        <Link
          href={NEW_MODELS_HREF}
          className="min-w-0 truncate rounded text-[12px] leading-4 ui-link focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus [@media(pointer:coarse)]:py-2"
        >
          {t('connections.kept.settings')}
        </Link>
      </div>
      <div className="space-y-2">
        {offers.map((offer) => (
          <OfferedModels
            key={offer.connection_id}
            offer={offer}
            heading={named ? offer.connection_name : null}
            isNew={isNew}
            className=""
            compact
            add={(model) => addConnectionModel(offer.connection_id, model)}
            focusName={(model) => addName(offer, model)}
            onAdded={(_, model) => {
              setRefocus(nearby(names, addName(offer, model)));
              onAdded(offer.connection_id, model);
              announceModelConnectionsChanged();
            }}
          />
        ))}
      </div>
    </section>
  );
}
