import { useEffect, useMemo, useState } from 'react';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { findSource, isSubscriptionId } from './providedModels';

// The server derives a model's levels from its provider's own listing, per model and agent, and
// answers them in `/config` (`model_efforts`). Nothing here guesses a level from a model's name.
// Auto (no level, the provider's default) is always offered.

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

/** What the server offers one agent for one model on one source; `null` when it cannot run it. */
export function effortOffer(
  config: AgentConfigApi | null,
  runtime: string,
  model: string,
  connectionId: string | null,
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
 * The level a composer holds, kept honest as its model changes: a level the newly chosen pair does
 * not offer is set back to Auto, and `dropped` names it. Waits for the config and a chosen model
 * before judging, and for the read that confirms a `provisional` config.
 */
export function useOfferedEffort(
  config: AgentConfigApi | null,
  runtime: string,
  model: string,
  connectionId: string | null,
  effort: string,
  setEffort: (effort: string) => void,
  provisional = false,
) {
  const offer = useMemo(
    () => effortOffer(config, runtime, model, connectionId),
    [config, runtime, model, connectionId],
  );
  const [dropped, setDropped] = useState('');
  useEffect(() => {
    if (!config || provisional || !model || effortFits(offer, effort)) return;
    setDropped(effort);
    setEffort('');
  }, [config, provisional, model, offer, effort, setEffort]);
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
 * What a follow-up sends for its level against the turn it inherits from: nothing when it is the
 * same, `"auto"` to clear an inherited level, else the level.
 */
export function effortOverride(inherited: string | undefined, effort: string) {
  if (effort === (inherited ?? '')) return {};
  return { reasoning_effort: effort || AUTO_EFFORT };
}
