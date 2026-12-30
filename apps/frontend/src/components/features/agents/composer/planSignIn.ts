import { useEffect, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import type { SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { formatComposerQuotaNotice } from '@/components/features/agents/subscriptionQuotaFormat';
import {
  keepsSignIn,
  subscriptionSources,
} from '@/components/features/agents/models/providedModels';
import { subscribeKeptSignInsChanged } from '@/lib/api/subscriptionSignInEvents';
import { subscriptionState } from '../subscriptionState';

/**
 * Whether an owner is signed in to an agent's vendor before a task on their own plan starts.
 * `kept`: the task starts signed in; `once`: can sign in now or in a task's Terminal tab, and
 * later tasks start signed in; `each`: every task signs in on its own (Claude Code / Antigravity);
 * `unknown`: not read, or could not be.
 */
export type PlanSignIn = 'kept' | 'once' | 'each' | 'unknown';

/** What a plan's label in the new-task Model list says on hover, by state. */
export const PLAN_SIGN_IN_NOTE: Readonly<Record<PlanSignIn, TranslationKey>> = {
  kept: 'subscription.planKept',
  once: 'subscription.planOnce',
  each: 'subscription.planEach',
  unknown: 'subscription.planUnknown',
};

/** The state's short form, beside an agent and a plan's label; none while it is unknown. */
export const PLAN_SIGN_IN_SHORT: Readonly<Record<PlanSignIn, TranslationKey | null>> = {
  kept: 'subscription.signedIn',
  once: 'subscription.signInAction',
  each: 'subscription.perTaskSignIn',
  unknown: null,
};

export interface SubscriptionPlanState {
  kept: ReadonlySet<string> | null;
  snapshots: ReadonlyMap<string, SubscriptionSnapshot>;
  formatNotice?: typeof formatComposerQuotaNotice;
}

const EMPTY_SNAPSHOTS: ReadonlyMap<string, SubscriptionSnapshot> = new Map();

/** The agents whose kept sign-in this config's plans would start with. */
function keptRuntimes(config: AgentConfigApi | null): string[] {
  const offered = subscriptionSources(config).flatMap((source) =>
    Object.values(source.model_runtimes).flat(),
  );
  return [...new Set(offered)].filter((runtime) => keepsSignIn(config, runtime));
}

/**
 * Kept sign-ins and passive quota snapshots for the config's offered subscription plans, read once
 * per config and refreshed whenever sign-in state changes.
 */
export function useSubscriptionPlanState(
  config: AgentConfigApi | null,
  account?: string,
): SubscriptionPlanState {
  const [state, setState] = useState<SubscriptionPlanState>({
    kept: null,
    snapshots: EMPTY_SNAPSHOTS,
  });
  const [revision, setRevision] = useState(0);
  const asks = config !== null && keptRuntimes(config).length > 0;

  useEffect(() => {
    if (!asks) return;
    return subscribeKeptSignInsChanged(() => setRevision((count) => count + 1));
  }, [asks]);

  useEffect(() => {
    if (!config || !asks) return;
    let live = true;
    const read = revision ? subscriptionState.reread(account) : subscriptionState.read(account);
    read.then(
      (next) => {
        if (!live) return;
        const saved = {
          kept: new Set(next.kept.map((entry) => entry.runtime)),
          snapshots: new Map(next.snapshots.map((snapshot) => [snapshot.runtime, snapshot])),
        };
        setState(saved);
        // Optional usage details must never hold up a saved sign-in.
        if (next.snapshots.some((snapshot) => snapshot.windows.length)) {
          void import('@/components/features/agents/subscriptionQuotaFormat').then(
            ({ formatComposerQuotaNotice }) => {
              if (live) setState({ ...saved, formatNotice: formatComposerQuotaNotice });
            },
            () => {}, // Keep the sign-in status if the extra chunk failed to load.
          );
        }
      },
      () => {
        if (live) setState({ kept: null, snapshots: EMPTY_SNAPSHOTS });
      },
    );
    return () => {
      live = false;
    };
  }, [config, asks, revision, account]);

  return asks ? state : { kept: null, snapshots: EMPTY_SNAPSHOTS };
}

/** Where `runtime`'s sign-in stands before a task on its owner's plan starts. */
export function planSignIn(
  config: AgentConfigApi | null,
  runtime: string,
  kept: ReadonlySet<string> | null,
): PlanSignIn {
  if (!keepsSignIn(config, runtime)) return 'each';
  if (kept === null) return 'unknown';
  return kept.has(runtime) ? 'kept' : 'once';
}
