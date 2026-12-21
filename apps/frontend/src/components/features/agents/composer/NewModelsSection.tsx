'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { addConnectionModel, type KeptModelOffer } from '@/lib/api/modelConnections';
import { NEW_MODELS_HREF } from '@/components/features/settings/navigation';
import { nearby, OfferedModels } from '@/components/features/settings/OfferedModels';
import { MENU_FOOTER_ACTION_ACCENT } from '@/components/ui/menuStyles';
import { announceModelConnectionsChanged } from './modelConnectionEvents';

/** A model's Add, by `data-focus`: one model can be offered for two connections. */
const addName = (offer: KeptModelOffer, model: string) => `add:${offer.connection_id}:${model}`;

const isNew = () => true;

/**
 * The new models (`useNewModels`) under the run settings panel's model list:
 * each marked New, under the connection it can be added to, with an Add that
 * does what Settings → Models' Add does and what adding one costs beside the
 * buttons. A connection is named only when more than one offers models, to
 * tell their Adds apart. Below them, a link to the same models in Settings →
 * Models. A model added here joins the list above once the composer reads its
 * connection again; its Add goes, and the next one offered takes focus, else
 * one before it. Nothing renders while there is nothing new to offer.
 */
export function NewModelsSection({
  offers,
  onAdded,
}: {
  offers: KeptModelOffer[];
  onAdded: (connection: string, model: string) => void;
}) {
  const t = useT();
  const id = useId();
  const section = useRef<HTMLElement>(null);
  // The Adds to give focus to once the section is drawn without the one just
  // pressed: the first that can take it does. Focus moved elsewhere stays.
  const [refocus, setRefocus] = useState<string[] | null>(null);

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
  return (
    <section
      ref={section}
      aria-labelledby={`${id}-title`}
      className="mt-1 border-t border-border pt-1"
    >
      <h3
        id={`${id}-title`}
        className="px-2.5 pb-1 pt-2 text-[12px] font-medium leading-4 text-muted"
      >
        {t('connections.kept.listTitle')}
      </h3>
      <div className="space-y-3 px-2.5 pb-1">
        {offers.map((offer) => (
          <OfferedModels
            key={offer.connection_id}
            offer={offer}
            heading={named ? offer.connection_name : null}
            isNew={isNew}
            className=""
            add={(model) => addConnectionModel(offer.connection_id, model)}
            focusName={(model) => addName(offer, model)}
            onAdded={(_, model) => {
              const names = offers.flatMap((each) =>
                each.models.map((name) => addName(each, name)),
              );
              setRefocus(nearby(names, addName(offer, model)));
              onAdded(offer.connection_id, model);
              announceModelConnectionsChanged();
            }}
          />
        ))}
      </div>
      <Link href={NEW_MODELS_HREF} className={MENU_FOOTER_ACTION_ACCENT}>
        {t('connections.kept.settings')}
      </Link>
    </section>
  );
}
