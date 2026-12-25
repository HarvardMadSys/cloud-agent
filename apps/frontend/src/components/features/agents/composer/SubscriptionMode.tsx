'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { useModelSetup } from '@/components/features/settings/modelSetup';
import { About } from '@/components/ui/About';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import { CloseIcon } from '@/components/ui/icons';
import { ModelConnectionNotice } from './ModelConnectionNotice';
import { PLAN_SIGN_IN_HINT } from './planSignIn';
import { modelsModeName } from './providedModels';
import type { ComposerModes } from './useComposerMode';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';

// The new-task composer's own-subscription mode (`ComposerMode`): the badge beside the run settings
// chip names the plan and offers the way back, and a line under the controls says how the owner
// signs in.

type Modes = Pick<
  ComposerModes,
  | 'mode'
  | 'runtime'
  | 'plan'
  | 'planSignIn'
  | 'planQuotaNotice'
  | 'hintId'
  | 'switchMode'
  | 'canLeavePlan'
>;

/** Whether a model connection has to be set up first, which a notice over the task box says. */
export function useModelNotice(
  config: AgentConfigApi | null,
  modes: Pick<ComposerModes, 'mode'>,
): boolean {
  const { setup } = useModelSetup();
  const needed = setup !== null || config?.model_connection_required === true;
  return config !== null && needed && modes.mode !== 'subscription';
}

/**
 * What the owner's model connections need before anything can run, which a plan does not use, and
 * how far setting them up is.
 */
export function ComposerModeNotices({
  config,
  modes,
}: {
  config: AgentConfigApi | null;
  modes: Pick<ComposerModes, 'mode'>;
}) {
  const shown = useModelNotice(config, modes);
  return (
    <DisclosingSlot>
      {config && shown ? <ModelConnectionNotice config={config} setupStays /> : null}
    </DisclosingSlot>
  );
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
          <CloseIcon size={14} />
        </button>
      ) : null}
    </span>
  );
}

/**
 * Under the controls while the agent runs on the owner's own plan: how they sign in. The line
 * describes the task box too (`describedBy`).
 */
export function PlanHint({
  modes,
  onSignIn,
}: {
  modes: Modes;
  onSignIn?: (target: PreTaskSignInTarget) => void;
}) {
  const t = useT();
  if (modes.mode !== 'subscription') return null;
  const names = modes.plan ? { agent: modes.plan.agent, account: modes.plan.name } : null;
  const hint = PLAN_SIGN_IN_HINT[modes.planSignIn ?? 'unknown'];
  const canSignInNow = Boolean(
    onSignIn && modes.planSignIn === 'once' && modes.plan && modes.runtime,
  );
  return (
    <div className="flex flex-wrap items-center gap-1 px-1.5 pb-0.5 text-xs leading-5 text-secondary">
      {canSignInNow && modes.plan ? (
        <p id={modes.hintId} className="inline-flex flex-wrap items-baseline gap-1">
          <button
            type="button"
            onClick={() =>
              onSignIn?.({
                runtime: modes.runtime,
                agent: modes.plan!.agent,
                account: modes.plan!.name,
              })
            }
            className="ui-focus-ring rounded font-medium text-accent hover:underline"
          >
            {t('subscription.signIn', { account: modes.plan.name })}
          </button>
          <span>{t(hint.line, names!)}</span>
        </p>
      ) : (
        <p id={modes.hintId}>{names ? t(hint.line, names) : t('subscription.modeSignInFirst')}</p>
      )}
      {names && hint.about ? (
        <About name={t('subscription.signIn', names)}>{t(hint.about, names)}</About>
      ) : null}
      {modes.planQuotaNotice ? (
        <span
          className={`inline-flex items-center gap-1 font-medium ${
            modes.planQuotaNotice.tone === 'error' ? 'text-status-error' : 'text-status-warning'
          }`}
        >
          <span aria-hidden="true" className="text-muted">
            ·
          </span>
          <span>{modes.planQuotaNotice.tag}</span>
        </span>
      ) : null}
    </div>
  );
}
