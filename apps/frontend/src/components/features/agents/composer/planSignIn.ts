import { useEffect, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import * as subscriptionLogins from '@/lib/api/subscriptionLogins';
import type { SubscriptionSnapshot, SubscriptionState } from '@/lib/api/subscriptionLogins';
import type { TranslationKey } from '@/lib/i18n/translate';
import { keepsSignIn, subscriptionSources } from './providedModels';
import { subscribeKeptSignInsChanged } from './subscriptionSignInEvents';

export {
  activeCooldownWindow,
  activeWarningWindow,
  formatComposerQuotaNotice,
  formatCooldownLabel,
  type ComposerQuotaNotice,
} from '@/lib/subscriptionQuotaFormat';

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

/**
 * The line under the controls while the agent runs on a plan (`PlanHint`): what the owner does to
 * sign in, and behind its (i) whether later tasks ask again.
 */
export const PLAN_SIGN_IN_HINT: Readonly<
  Record<PlanSignIn, { line: TranslationKey; about?: TranslationKey }>
> = {
  kept: { line: 'subscription.modeSignedIn' },
  once: { line: 'subscription.modeSignInOrAfterNamed', about: 'subscription.modeSignInOnce' },
  each: { line: 'subscription.modeSignInFirstNamed', about: 'subscription.modeSignInEach' },
  unknown: { line: 'subscription.modeSignInFirstNamed' },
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
}

const EMPTY_SNAPSHOTS: ReadonlyMap<string, SubscriptionSnapshot> = new Map();

/** The agents whose kept sign-in this config's plans would start with. */
function keptRuntimes(config: AgentConfigApi | null): string[] {
  const offered = subscriptionSources(config).flatMap((source) =>
    Object.values(source.model_runtimes).flat(),
  );
  return [...new Set(offered)].filter((runtime) => keepsSignIn(config, runtime));
}

function readSubscriptionState(): Promise<SubscriptionState> {
  if (Object.prototype.hasOwnProperty.call(subscriptionLogins, 'getSubscriptionState')) {
    return subscriptionLogins.getSubscriptionState();
  }
  return subscriptionLogins.listKeptSignIns().then((kept) => ({ kept, snapshots: [] }));
}

// One read per config read: the composer's mode and model hooks both ask with the same config.
const reads = new WeakMap<AgentConfigApi, Promise<SubscriptionPlanState>>();

function stateRead(config: AgentConfigApi, force = false): Promise<SubscriptionPlanState> {
  if (force) reads.delete(config);
  let read = reads.get(config);
  if (!read) {
    read = readSubscriptionState().then((state) => ({
      kept: new Set(state.kept.map((entry) => entry.runtime)),
      snapshots: new Map(state.snapshots.map((snapshot) => [snapshot.runtime, snapshot])),
    }));
    reads.set(config, read);
  }
  return read;
}

/**
 * Kept sign-ins and passive quota snapshots for the config's offered subscription plans, read once
 * per config and refreshed whenever sign-in state changes.
 */
export function useSubscriptionPlanState(config: AgentConfigApi | null): SubscriptionPlanState {
  const [state, setState] = useState<SubscriptionPlanState>({
    kept: null,
    snapshots: EMPTY_SNAPSHOTS,
  });
  const [revision, setRevision] = useState(0);
  const asks = config !== null && subscriptionSources(config).length > 0;

  useEffect(() => {
    if (!asks) return;
    return subscribeKeptSignInsChanged(() => setRevision((count) => count + 1));
  }, [asks]);

  useEffect(() => {
    if (!config || !asks) return;
    let live = true;
    stateRead(config, revision > 0).then(
      (next) => {
        if (live) setState(next);
      },
      () => {
        if (live) setState({ kept: null, snapshots: EMPTY_SNAPSHOTS });
      },
    );
    return () => {
      live = false;
    };
  }, [config, asks, revision]);

  return asks ? state : { kept: null, snapshots: EMPTY_SNAPSHOTS };
}

/**
 * The agents whose sign-in is kept for the owner, or null until that is read or where it could not
 * be. Refreshes live whenever a pre-task sign-in completes or a kept sign-in is forgotten.
 */
export function useKeptSignIns(config: AgentConfigApi | null): ReadonlySet<string> | null {
  const [kept, setKept] = useState<ReadonlySet<string> | null>(null);
  const [revision, setRevision] = useState(0);
  const asks = config !== null && keptRuntimes(config).length > 0;

  useEffect(() => {
    if (!asks) return;
    return subscribeKeptSignInsChanged(() => setRevision((count) => count + 1));
  }, [asks]);

  useEffect(() => {
    if (!config || !asks) return;
    let live = true;
    stateRead(config, revision > 0).then(
      (next) => {
        if (live) setKept(next.kept);
      },
      () => {
        if (live) setKept(null);
      },
    );
    return () => {
      live = false;
    };
  }, [config, asks, revision]);
  return asks ? kept : null;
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
