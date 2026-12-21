import { useEffect, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import { listKeptSignIns } from '@/lib/api/subscriptionLogins';
import type { TranslationKey } from '@/lib/i18n/translate';
import { keepsSignIn, subscriptionSources } from './providedModels';

/**
 * Whether an owner is signed in to an agent's vendor before a task on their
 * own plan starts, as far as anything outside a sandbox can know.
 *
 * The sign-in runs the agent's own login as the task's agent, in the task's
 * sandbox, which the task's first turn creates: the task opens on that login
 * in its Terminal tab before the agent starts, and nothing can run it sooner.
 * A plan's model is therefore never refused here: the next step is said
 * instead. A deployment keeps the sign-in to some agents for the owner's
 * other tasks, never to Claude Code's or Antigravity's
 * (`kept_sign_in_runtimes`), so:
 *
 * - `kept`: one is kept, and the task starts signed in;
 * - `once`: none is kept yet: the task asks for one, and later tasks start
 *   signed in;
 * - `each`: the agent's sign-in is never kept: every task asks for one;
 * - `unknown`: whether one is kept has not been read, or could not be. The
 *   Model menu claims neither; the line under the controls says sign-in comes
 *   first, which a kept sign-in only skips.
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
 * The sign-in's half of the line under the controls while the agent runs on
 * a plan (`PlanHint`), by state: what happens once the owner sends.
 */
export const PLAN_SIGN_IN_HINT: Readonly<Record<PlanSignIn, TranslationKey>> = {
  kept: 'subscription.modeSignedIn',
  once: 'subscription.modeSignInOnce',
  each: 'subscription.modeSignInEach',
  unknown: 'subscription.modeSignInFirstNamed',
};

/** The state's short form, beside an agent and a plan's label; none while it is unknown. */
export const PLAN_SIGN_IN_SHORT: Readonly<Record<PlanSignIn, TranslationKey | null>> = {
  kept: 'subscription.signedIn',
  once: 'subscription.signInToUse',
  each: 'subscription.signInToUse',
  unknown: null,
};

/** The agents whose kept sign-in this config's plans would start with. */
function keptRuntimes(config: AgentConfigApi | null): string[] {
  const offered = subscriptionSources(config).flatMap((source) =>
    Object.values(source.model_runtimes).flat(),
  );
  return [...new Set(offered)].filter((runtime) => keepsSignIn(config, runtime));
}

// One read per config read: the new-task composer's mode and model hooks both
// ask, with the same config, and a config read again (on return to the tab, or
// after a connection changed) reads the kept sign-ins again.
const reads = new WeakMap<AgentConfigApi, Promise<ReadonlySet<string>>>();

function keptRead(config: AgentConfigApi): Promise<ReadonlySet<string>> {
  let read = reads.get(config);
  if (!read) {
    read = listKeptSignIns().then((kept) => new Set(kept.map((entry) => entry.runtime)));
    reads.set(config, read);
  }
  return read;
}

/**
 * The agents whose sign-in is kept for the owner, or null until that is read
 * or where it could not be. Read only while a plan on offer would start with a
 * kept sign-in. A read for a newer config keeps showing the last answer until
 * its own arrives.
 */
export function useKeptSignIns(config: AgentConfigApi | null): ReadonlySet<string> | null {
  const [kept, setKept] = useState<ReadonlySet<string> | null>(null);
  const asks = config !== null && keptRuntimes(config).length > 0;
  useEffect(() => {
    if (!config || !asks) return;
    let live = true;
    keptRead(config).then(
      (runtimes) => {
        if (live) setKept(runtimes);
      },
      () => {
        if (live) setKept(null);
      },
    );
    return () => {
      live = false;
    };
  }, [config, asks]);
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
