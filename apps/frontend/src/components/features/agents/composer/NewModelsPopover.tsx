'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { addConnectionModel, type KeptModelOffer } from '@/lib/api/modelConnections';
import { NEW_MODELS_HREF } from '@/components/features/settings/navigation';
import { nearby, OfferedModels } from '@/components/features/settings/OfferedModels';
import { MENU_FOOTER_ACTION_ACCENT } from '@/components/ui/menuStyles';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { COMPOSER_MENU_SURFACE } from './composerMenuStyles';
import { announceModelConnectionsChanged } from './modelConnectionEvents';
import { useComposerMenuLayout } from './useComposerMenuLayout';

/** A model's Add, by `data-focus`: one model can be offered for two connections. */
const addName = (offer: KeptModelOffer, model: string) => `add:${offer.connection_id}:${model}`;

/**
 * The new models the composer's line counts, opened from it: each under the
 * connection it can be added to, with an Add that does what Settings →
 * Models' Add does, and what adding one costs beside the buttons. A
 * connection is named only when more than one offers models, to tell their
 * Adds apart. Below them, a link to the same models in Settings → Models.
 *
 * A dialog that is not modal: it takes focus as it opens (the first Add),
 * Escape closes it and gives focus back to the line, and a press or focus
 * outside closes it where that left focus. Once a model is added its Add
 * goes: the next one offered takes focus, else one before it. The line goes
 * once the last is added, and its own effect gives focus to the task box.
 */
export function NewModelsPopover({
  id,
  offers,
  triggerRef,
  anchorRef,
  onClose,
  onAdded,
}: {
  id: string;
  offers: KeptModelOffer[];
  /** The line's button, which opened the panel and gets focus back on Escape. */
  triggerRef: RefObject<HTMLButtonElement>;
  /** The whole line, the trigger and its Not now: focus and presses there stay inside. */
  anchorRef?: RefObject<HTMLElement>;
  onClose: () => void;
  onAdded: (connection: string, model: string) => void;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const style = useComposerMenuLayout(true, panel, { takesFocus: true });
  // The Adds to give focus to once the panel is drawn without the one just
  // pressed: the first that can take it does. Focus moved elsewhere stays.
  const [refocus, setRefocus] = useState<string[] | null>(null);

  useEffect(() => {
    const first = panel.current?.querySelector<HTMLElement>('[data-focus]:not(:disabled), a[href]');
    first?.focus();
  }, []);

  useEffect(() => {
    if (!refocus) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = [
      ...(panel.current?.querySelectorAll<HTMLButtonElement>('[data-focus]:not(:disabled)') ?? []),
    ];
    const target = refocus
      .map((name) => controls.find((control) => control.dataset.focus === name))
      .find(Boolean);
    (target ?? controls[0] ?? panel.current?.querySelector<HTMLElement>('a[href]'))?.focus();
  }, [refocus]);

  useEffect(() => {
    function outside(event: Event) {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (panel.current?.contains(target) || triggerRef.current?.contains(target)) return;
      if (anchorRef?.current?.contains(target)) return;
      onClose();
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
    };
  }, [onClose, triggerRef, anchorRef]);

  // Escape belongs to this panel, and never reaches the page's own shortcut.
  useTopLayerEscape(true, onClose, triggerRef);

  const named = offers.length > 1;
  return (
    <div
      ref={panel}
      id={id}
      role="dialog"
      aria-labelledby={`${id}-title`}
      style={style}
      className={`${COMPOSER_MENU_SURFACE} mx-auto max-w-md`}
    >
      <p id={`${id}-title`} className="px-1.5 pt-1 text-sm font-semibold">
        {t('connections.kept.listTitle')}
      </p>
      <div className="space-y-4 px-1.5 pb-2 pt-1">
        {offers.map((offer) => (
          <OfferedModels
            key={offer.connection_id}
            offer={offer}
            heading={named ? offer.connection_name : null}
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
      <div className="border-t border-border pt-1.5">
        <Link href={NEW_MODELS_HREF} className={MENU_FOOTER_ACTION_ACCENT}>
          {t('connections.kept.settings')}
        </Link>
      </div>
    </div>
  );
}
