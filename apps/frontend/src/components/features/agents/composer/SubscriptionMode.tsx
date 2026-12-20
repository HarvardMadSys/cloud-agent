'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { listKeptSignIns } from '@/lib/api/subscriptionLogins';
import { ModelConnectionNotice } from './ModelConnectionNotice';
import { keepsSignIn, modelsModeName } from './providedModels';
import type { ComposerModes } from './useComposerMode';

// The new-task composer's own-subscription mode (`ComposerMode`), apart from
// the model connections nearly every task runs on. The owner enters it by
// choosing a model under their plan's heading in the Model menu, or an agent
// only a plan runs. While it is on, a badge beside the Model control names the
// plan with a one-click way back, and a line under the controls says where the
// agent signs in. Both name what the other mode runs on where one name covers
// it (`modelsModeName`), the deployment's provider for most owners, and say
// "a model connection" only where none does. Nothing is drawn above the
// composer for it: the owner is looking at the controls when they choose.
// Signing in comes before the agent starts: the line says so, for the plan's
// agent, unless the owner's sign-in to it is kept for their tasks, which then
// start signed in.

type Modes = Pick<
  ComposerModes,
  'mode' | 'plan' | 'runtime' | 'hintId' | 'switchMode' | 'canLeavePlan'
>;

/**
 * Above the composer: what the owner's model connections need before anything
 * can run, which a plan does not use. New models a connection could add are
 * one line below the composer (`KeptModelsNotice`).
 */
export function ComposerModeNotices({
  config,
  modes,
}: {
  config: AgentConfigApi | null;
  modes: Pick<ComposerModes, 'mode'>;
}) {
  return modes.mode === 'subscription' ? null : <ModelConnectionNotice config={config} />;
}

/** The way back's words: the one name the other mode runs on, or the generic one. */
function leaveLabel(config: AgentConfigApi | null, t: ReturnType<typeof useT>): string {
  const name = modelsModeName(config);
  return name ? t('subscription.modeLeaveNamed', { name }) : t('subscription.modeLeave');
}

/**
 * Beside the run settings chip while the agent runs on the owner's own plan:
 * the plan's name, and the way back to the model connection the composer
 * showed before. Leaving opens the run settings on the Model control, which
 * then shows that connection's model. Where no agent runs on a model
 * connection there is no way back to offer. It keeps its width: on a narrow
 * row, Run moves to a line of its own instead.
 */
export function PlanBadge({
  config,
  modes,
  onLeft,
}: {
  config: AgentConfigApi | null;
  modes: Modes;
  onLeft: () => void;
}) {
  const t = useT();
  if (modes.mode !== 'subscription') return null;
  const leave = leaveLabel(config, t);
  return (
    <span className="inline-flex min-h-8 max-w-full shrink-0 items-center gap-0.5 rounded-full bg-accent-subtle py-0.5 pl-2.5 pr-0.5 text-xs font-medium text-accent [@media(pointer:coarse)]:min-h-11">
      <span className="min-w-0 truncate">
        {modes.plan ? t('subscription.plan', { account: modes.plan.name }) : t('subscription.own')}
      </span>
      {modes.canLeavePlan ? (
        <button
          type="button"
          aria-label={leave}
          title={leave}
          onClick={() => {
            modes.switchMode('models');
            onLeft();
          }}
          className="ui-focus-ring inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full hover:bg-accent/10 [@media(pointer:coarse)]:h-10 [@media(pointer:coarse)]:w-10"
        >
          <svg
            aria-hidden
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.8}
            className="h-3.5 w-3.5"
          >
            <path strokeLinecap="round" d="M6 6l8 8M14 6l-8 8" />
          </svg>
        </button>
      ) : null}
    </span>
  );
}

/**
 * Under the composer's controls while the agent runs on the owner's own plan:
 * what that means, and that the owner signs in before the agent starts. It
 * describes the task box too (`describedBy`); the badge above it is the way back.
 */
export function PlanHint({ config, modes }: { config: AgentConfigApi | null; modes: Modes }) {
  const t = useT();
  const plan = modes.mode === 'subscription' ? modes.plan : undefined;
  const signedIn = useKeptSignIn(plan && keepsSignIn(config, modes.runtime) ? modes.runtime : null);
  if (modes.mode !== 'subscription') return null;
  const name = modelsModeName(config);
  const names = plan ? { agent: plan.agent, account: plan.name } : null;
  return (
    <p id={modes.hintId} className="px-1.5 pb-0.5 text-xs leading-5 text-muted">
      {name ? t('subscription.modeDescriptionNamed', { name }) : t('subscription.modeDescription')}{' '}
      {names
        ? t(signedIn ? 'subscription.modeSignedIn' : 'subscription.modeSignInFirstNamed', names)
        : t('subscription.modeSignInFirst')}
    </p>
  );
}

/**
 * Whether the owner's sign-in to `runtime` is kept for their tasks, so that a
 * new task starts signed in. Asked only for an agent whose sign-in the
 * deployment keeps; false until the list answers, and where it cannot: the
 * line then says sign-in comes first, which a kept sign-in only skips.
 */
function useKeptSignIn(runtime: string | null): boolean {
  const [kept, setKept] = useState<{ runtime: string; signedIn: boolean } | null>(null);
  useEffect(() => {
    if (!runtime) return;
    const controller = new AbortController();
    listKeptSignIns(controller.signal)
      .then((list) =>
        setKept({ runtime, signedIn: list.some((entry) => entry.runtime === runtime) }),
      )
      .catch(() => {
        // Unknown: the line says sign-in comes first, which stays true enough.
      });
    return () => controller.abort();
  }, [runtime]);
  return runtime !== null && kept?.runtime === runtime && kept.signedIn;
}
