'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { ModelConnectionsLink } from '@/components/features/settings/ModelConnectionsLink';
import { useKeptModels } from '@/components/features/settings/useKeptModels';
import { NEW_TASK_PROMPT_ID } from '../firstRun';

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

function remember(models: string[]) {
  try {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(models.slice(-REMEMBERED)));
  } catch {
    // Without storage the choice lasts as long as the page.
  }
}

/**
 * New models the deployment's sign-in provider keeps for this service, as one
 * line under the new-task composer: how many there are, and a link to
 * Settings → Models. There each is offered on the connection that can add it,
 * with what adding one costs, and the composer lists it once it is added. The
 * line stays out of the way of the task box, which is what the page is for.
 * "Not now" sets the models counted aside in this browser; they stay on offer
 * under Settings → Models. `hidden` reads nothing: the agent then runs on its
 * owner's own plan, not on a connection.
 */
export function KeptModelsNotice({
  config,
  hidden = false,
}: {
  config: AgentConfigApi | null;
  hidden?: boolean;
}) {
  const t = useT();
  const offers = useKeptModels(
    !hidden && config?.model_connections_enabled === true && config.kept_models,
  );
  const [dismissed, setDismissed] = useState<string[]>(remembered);
  // Not now takes the line away, and the focus it had with it: the new-task
  // box takes it. Focus the owner moved elsewhere meanwhile stays.
  const [refocus, setRefocus] = useState(false);
  useEffect(() => {
    if (!refocus) return;
    setRefocus(false);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    document.getElementById(NEW_TASK_PROMPT_ID)?.focus();
  }, [refocus]);
  // One model offered for two connections is still one new model.
  const models = [...new Set(offers.flatMap((offer) => offer.models))].filter(
    (model) => !dismissed.includes(model),
  );
  if (models.length === 0) return null;

  function setAside() {
    const next = [...new Set([...dismissed, ...models])];
    setDismissed(next);
    remember(next);
    setRefocus(true);
  }

  return (
    <div className="mt-3 flex justify-center">
      <p className="inline-flex min-w-0 max-w-full items-center gap-0.5 rounded-full border border-border bg-surface-muted/60 py-0.5 pl-3 pr-0.5 text-xs text-muted">
        <ModelConnectionsLink className="ui-focus-ring inline-flex min-h-7 min-w-0 items-center gap-1.5 rounded-full hover:text-foreground [@media(pointer:coarse)]:min-h-11">
          <span className="truncate">
            {models.length === 1
              ? t('connections.kept.chipOne')
              : t('connections.kept.chip', { count: models.length })}
          </span>{' '}
          <span aria-hidden="true">·</span>{' '}
          <span className="shrink-0 font-medium text-accent">{t('connections.kept.review')}</span>
        </ModelConnectionsLink>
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
    </div>
  );
}
