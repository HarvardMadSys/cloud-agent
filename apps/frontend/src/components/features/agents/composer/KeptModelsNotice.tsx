'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  newModels,
  offersShown,
  rememberSetAside,
  setAsideModels,
  type AddedModel,
} from '@/components/features/settings/newModels';
import { useKeptModels } from '@/components/features/settings/useKeptModels';
import { NEW_TASK_PROMPT_ID } from '../firstRun';
import { NewModelsPopover } from './NewModelsPopover';

/**
 * New models the deployment's sign-in provider keeps for this service, as one
 * line under the new-task composer: how many there are (`newModels`). The
 * line opens a list of them (`NewModelsPopover`), each with an Add and what
 * adding one costs, and a link to the same models in Settings → Models,
 * where they are marked New. The composer lists a model once it is added.
 * The line stays out of the way of the task box, which is what the page is
 * for. "Not now" sets the models counted aside in this browser; they stay on
 * offer under Settings → Models. `hidden` reads nothing: the agent then runs
 * on its owner's own plan, not on a connection.
 */
export function KeptModelsNotice({
  config,
  hidden = false,
}: {
  config: AgentConfigApi | null;
  hidden?: boolean;
}) {
  const t = useT();
  const id = useId();
  const offers = useKeptModels(
    !hidden && config?.model_connections_enabled === true && config.kept_models,
  );
  const [dismissed, setDismissed] = useState<string[]>(setAsideModels);
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const pill = useRef<HTMLParagraphElement>(null);
  const close = useCallback(() => setOpen(false), []);
  // Models added from the list, until the offers are read again without them.
  const [added, setAdded] = useState<AddedModel[]>([]);
  const counted = added.filter((item) =>
    offers.some(
      (offer) => offer.connection_id === item.connection && offer.models.includes(item.model),
    ),
  );
  if (counted.length !== added.length) setAdded(counted);
  // Not now, or adding the last model, takes the line away, and the focus it
  // had with it: the new-task box takes it. Focus the owner moved elsewhere
  // meanwhile stays, as does focus the list gave to its next Add.
  const [refocus, setRefocus] = useState(false);
  useEffect(() => {
    if (!refocus) return;
    setRefocus(false);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    document.getElementById(NEW_TASK_PROMPT_ID)?.focus();
  }, [refocus]);
  const shown = offersShown(offers, dismissed, counted);
  const models = newModels(shown, []);
  if (models.length === 0) {
    // Models offered later come as a line, never as a list already open.
    if (open) setOpen(false);
    return null;
  }

  function setAside() {
    const next = [...new Set([...dismissed, ...models])];
    setDismissed(next);
    rememberSetAside(next);
    setOpen(false);
    setRefocus(true);
  }

  return (
    <div className="relative mt-3 flex justify-center">
      <p
        ref={pill}
        className="inline-flex min-w-0 max-w-full items-center gap-0.5 rounded-full border border-border bg-surface-muted/60 py-0.5 pl-3 pr-0.5 text-xs text-muted"
      >
        <button
          ref={trigger}
          type="button"
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          onClick={() => setOpen((current) => !current)}
          className="ui-focus-ring inline-flex min-h-7 min-w-0 items-center gap-1.5 rounded-full hover:text-foreground [@media(pointer:coarse)]:min-h-11"
        >
          <span className="truncate">
            {models.length === 1
              ? t('connections.kept.chipOne')
              : t('connections.kept.chip', { count: models.length })}
          </span>{' '}
          <span aria-hidden="true">·</span>{' '}
          <span className="shrink-0 font-medium text-accent">{t('connections.kept.review')}</span>
        </button>
        <button
          type="button"
          aria-label={t('connections.kept.dismiss')}
          title={t('connections.kept.dismiss')}
          onClick={setAside}
          className="ui-focus-ring inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.8}
            strokeLinecap="round"
            className="h-3.5 w-3.5"
          >
            <path d="m6 6 8 8M14 6l-8 8" />
          </svg>
        </button>
      </p>
      {open ? (
        <NewModelsPopover
          id={id}
          offers={shown}
          triggerRef={trigger}
          anchorRef={pill}
          onClose={close}
          onAdded={(connection, model) => {
            setAdded((current) => [...current, { connection, model }]);
            setRefocus(true);
          }}
        />
      ) : null}
    </div>
  );
}
