'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { ModelConnectionNotice } from './ModelConnectionNotice';
import { PLAN_SIGN_IN_HINT } from './planSignIn';
import { modelsModeName } from './providedModels';
import type { ComposerModes } from './useComposerMode';

// The new-task composer's own-subscription mode (`ComposerMode`): the badge beside the run settings
// chip names the plan and offers the way back, and a line under the controls says whether the owner
// signs in before the agent starts.

type Modes = Pick<
  ComposerModes,
  'mode' | 'plan' | 'planSignIn' | 'hintId' | 'switchMode' | 'canLeavePlan'
>;

/** What the owner's model connections need before anything can run, which a plan does not use. */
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
 * The plan's name while the agent runs on it, and the way back to the model connection where some
 * agent runs on one.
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
          className="ui-focus-ring ui-press inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full hover:bg-accent/10 [@media(pointer:coarse)]:h-10 [@media(pointer:coarse)]:w-10"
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
 * Under the controls while the agent runs on the owner's own plan. It describes the task box too
 * (`describedBy`).
 */
export function PlanHint({ config, modes }: { config: AgentConfigApi | null; modes: Modes }) {
  const t = useT();
  if (modes.mode !== 'subscription') return null;
  const name = modelsModeName(config);
  const description = name
    ? t('subscription.modeDescriptionNamed', { name })
    : t('subscription.modeDescription');
  const names = modes.plan ? { agent: modes.plan.agent, account: modes.plan.name } : null;
  const signIn = names
    ? t(PLAN_SIGN_IN_HINT[modes.planSignIn ?? 'unknown'], names)
    : t('subscription.modeSignInFirst');
  return (
    <p id={modes.hintId} className="px-1.5 pb-0.5 text-xs leading-5 text-secondary">
      {t('subscription.modeHint', { description, signIn })}
    </p>
  );
}
