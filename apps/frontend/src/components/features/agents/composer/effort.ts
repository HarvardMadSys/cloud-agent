import { useEffect, useMemo, useState } from 'react';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { findSource, isSubscriptionId } from './providedModels';

// Which reasoning levels a turn may run at.
//
// **What the model's provider declares, narrowed to what the agent can send.**
// The server derives it from the provider's own model listing, per model, per
// agent, for the API that agent's turn finally calls, and answers it in
// `/config` (`model_efforts` on each of the owner's connections and on each
// source the deployment provides). Nothing here guesses a
// level from a model's name or offers a fixed list. Auto -- no level, the
// provider's default -- is always offered and is the default; a provider that
// declares nothing offers Auto alone, and the composer says why.
//
// On the owner's own plan, the server lists levels only for a model whose
// vendor documents them, and leaves every other model out of `model_efforts`:
// such a model runs at Auto only, the agent choosing its own level. The
// control stays, offering Auto alone and saying so (`PLAN_AUTO_ONLY`).

/** The picker's value for Auto. The composer state holds `''` for it. */
export const AUTO_EFFORT = 'auto';

const LEVEL_LABELS: Readonly<Record<string, TranslationKey>> = {
  [AUTO_EFFORT]: 'effort.auto',
  none: 'effort.level.none',
  minimal: 'effort.level.minimal',
  low: 'effort.level.low',
  medium: 'effort.level.medium',
  high: 'effort.level.high',
  xhigh: 'effort.level.xhigh',
  max: 'effort.level.max',
};

/** A level as the owner reads it ("High", "Extra high"); a level with no name reads as sent. */
export function effortLabel(level: string, t: Translator): string {
  return Object.hasOwn(LEVEL_LABELS, level) ? t(LEVEL_LABELS[level]) : level;
}

/** Auto, then `levels`: what a Reasoning menu lists, in one line. */
export function effortList(levels: readonly string[], t: Translator): string {
  return [AUTO_EFFORT, ...levels].map((level) => effortLabel(level, t)).join(', ');
}

/** A model on the owner's own plan whose vendor documents no level. */
export const PLAN_AUTO_ONLY: ModelEffortOfferApi = {
  status: 'unsupported',
  levels: [],
  reason: 'subscription_auto_only',
};

/**
 * What the server offers one agent for one model on one source, the owner's
 * own connection, a provided one or their own plan; `null` when it cannot
 * run it.
 */
export function effortOffer(
  config: AgentConfigApi | null,
  runtime: string,
  model: string,
  connectionId: string | null = null,
): ModelEffortOfferApi | null {
  if (!config || !model || !connectionId) return null;
  const connection = findSource(config, connectionId);
  if (!connection?.model_runtimes?.[model]?.includes(runtime)) return null;
  const offer = connection.model_efforts[model]?.[runtime];
  return offer ?? (isSubscriptionId(connectionId) ? PLAN_AUTO_ONLY : null);
}

/** Whether `effort` (`''` is Auto) can run on `offer`. */
export function effortFits(offer: ModelEffortOfferApi | null, effort: string): boolean {
  return !effort || Boolean(offer && offer.status === 'supported' && offer.levels.includes(effort));
}

/**
 * The level a composer holds for a new task or Side Chat, kept honest as its
 * model changes: a level the newly chosen pair does not offer is set back to
 * Auto *visibly* -- `dropped` names it so the composer can say so -- never to
 * another level. Waits for the config and a chosen model before judging, since
 * before then nothing is known rather than nothing offered.
 */
export function useOfferedEffort(
  config: AgentConfigApi | null,
  runtime: string,
  model: string,
  connectionId: string | null,
  effort: string,
  setEffort: (effort: string) => void,
) {
  const offer = useMemo(
    () => effortOffer(config, runtime, model, connectionId),
    [config, runtime, model, connectionId],
  );
  const [dropped, setDropped] = useState('');
  useEffect(() => {
    if (!config || !model || effortFits(offer, effort)) return;
    setDropped(effort);
    setEffort('');
  }, [config, model, offer, effort, setEffort]);
  return {
    offer,
    dropped,
    choose(next: string) {
      setDropped('');
      setEffort(next);
    },
  };
}

/**
 * What a follow-up sends for its level against the turn it inherits from:
 * nothing when it is the same, `"auto"` to clear an inherited level, else the
 * level.
 */
export function effortOverride(inherited: string | undefined, effort: string) {
  if (effort === (inherited ?? '')) return {};
  return { reasoning_effort: effort || AUTO_EFFORT };
}
