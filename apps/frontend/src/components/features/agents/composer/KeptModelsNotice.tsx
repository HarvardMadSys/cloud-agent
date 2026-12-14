'use client';

import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { addConnectionModel, type KeptModelOffer } from '@/lib/api/modelConnections';
import { ModelConnectionsLink } from '@/components/features/settings/ModelConnectionsLink';
import { nearby, OfferedModels } from '@/components/features/settings/OfferedModels';
import { useKeptModels } from '@/components/features/settings/useKeptModels';
import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { announceModelConnectionsChanged } from './modelConnectionEvents';

/** Where this browser remembers the offered models its owner set aside. */
export const DISMISSED_KEPT_MODELS = 'agents.kept-models.dismissed';
/** At most this many are remembered; the oldest go first. */
const REMEMBERED = 200;

function remembered(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED_KEPT_MODELS) ?? '[]');
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

/** A model's Add, by `data-focus`: one model can be offered for two connections. */
const addName = (offer: KeptModelOffer, model: string) => `add:${offer.connection_id}:${model}`;

function remember(models: string[]) {
  try {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(models.slice(-REMEMBERED)));
  } catch {
    // Without storage the choice lasts as long as the page.
  }
}

/**
 * New models the deployment's sign-in provider keeps for this service, shown
 * where tasks start: each can be added to the owner's connection with one
 * click, which verifies it with the connection's own key, and the composer
 * lists it once it is added. "Not now" sets the models shown aside in this
 * browser; they stay on offer under Settings → Models.
 */
export function KeptModelsNotice({ config }: { config: AgentConfigApi | null }) {
  const t = useT();
  const offers = useKeptModels(config?.model_connections_enabled === true && config.kept_models);
  const [dismissed, setDismissed] = useState<string[]>(remembered);
  // An added model's Add goes with it, and a browser gives focus to the page.
  // `refocus` names, by `data-focus`, the Adds to give it to once the notice
  // is drawn anew: the first that can take it does, else the new-task box.
  // Focus the owner moved elsewhere meanwhile stays.
  const region = useRef<HTMLDivElement>(null);
  const [refocus, setRefocus] = useState<string[] | null>(null);
  useEffect(() => {
    if (!refocus) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = [
      ...(region.current?.querySelectorAll<HTMLButtonElement>('[data-focus]') ?? []),
    ];
    const target = refocus
      .map((name) =>
        controls.find((control) => control.dataset.focus === name && !control.disabled),
      )
      .find(Boolean);
    (target ?? document.getElementById(NEW_TASK_PROMPT_ID))?.focus();
  }, [refocus]);
  const shown = offers
    .map((offer) => ({
      ...offer,
      models: offer.models.filter((model) => !dismissed.includes(model)),
    }))
    .filter((offer) => offer.models.length > 0);
  if (shown.length === 0) return null;

  function setAside() {
    const next = [...new Set([...dismissed, ...shown.flatMap((offer) => offer.models)])];
    setDismissed(next);
    remember(next);
    // Every model shown is set aside, so the notice goes with Not now: no Add
    // is left to name, and the new-task box takes focus.
    setRefocus([]);
  }

  return (
    <div
      ref={region}
      role="region"
      aria-label={t('connections.kept.noticeTitle')}
      className="my-3 min-w-0 space-y-1 rounded-xl border border-border p-4"
    >
      <p className="text-sm font-medium">{t('connections.kept.noticeTitle')}</p>
      {shown.map((offer) => (
        <OfferedModels
          key={offer.connection_id}
          offer={offer}
          // The notice's own title says what these are. It names a connection
          // only when it offers models for more than one, to tell them apart.
          heading={shown.length > 1 ? offer.connection_name : null}
          add={(model) => addConnectionModel(offer.connection_id, model)}
          focusName={(model) => addName(offer, model)}
          onAdded={(_, model) => {
            // The next model's Add, else one before it, in this notice.
            const names = shown.flatMap((each) => each.models.map((name) => addName(each, name)));
            setRefocus(nearby(names, addName(offer, model)));
            announceModelConnectionsChanged();
          }}
        />
      ))}
      <div className="flex flex-wrap gap-2 pt-2">
        <ModelConnectionsLink className="ui-button ui-button-secondary inline-flex min-h-11 max-w-full items-center whitespace-normal">
          {t('connections.kept.manage')}
        </ModelConnectionsLink>
        <button type="button" className="ui-button ui-button-secondary min-h-11" onClick={setAside}>
          {t('connections.kept.dismiss')}
        </button>
      </div>
    </div>
  );
}
