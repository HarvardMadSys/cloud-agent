'use client';

import { useId } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { ModelNotices } from './ModelConnectionNotice';
import { modelsModeName } from './providedModels';
import type { ComposerModes } from './useComposerMode';

// The new-task composer's own-subscription mode (`ComposerMode`), kept apart
// from the model connections nearly every task runs on: a quiet way in below
// the composer and, while the mode is on, a box above it saying what the agent
// runs on, where its sign-in happens, and the way back. The box names what the
// other mode runs on where one name covers it (`modelsModeName`), the
// deployment's provider for most owners, and says "a model connection" only
// where none does.

type Modes = Pick<ComposerModes, 'mode' | 'hintId' | 'switchMode' | 'subscriptionOffered'>;

/** Below the composer, where some agent can run on its owner's own plan. */
export function SubscriptionModeOffer({ modes, hidden }: { modes: Modes; hidden: boolean }) {
  const t = useT();
  if (!modes.subscriptionOffered || hidden) return null;
  return (
    <p className="mt-2 text-center text-xs leading-5 text-muted">
      {t('subscription.modeOffer')}{' '}
      <button
        type="button"
        onClick={() => modes.switchMode('subscription')}
        className="ui-focus-ring rounded font-medium text-accent hover:underline"
      >
        {t('subscription.modeUse')}
      </button>
    </p>
  );
}

/**
 * Above the composer: the subscription mode's box, or else what the owner's
 * model connections need, which that mode does not use.
 */
export function ComposerModeNotices({
  config,
  modes,
}: {
  config: AgentConfigApi | null;
  modes: Modes;
}) {
  if (modes.mode !== 'subscription') return <ModelNotices config={config} />;
  return (
    <SubscriptionModeBox
      descriptionId={modes.hintId}
      modelsName={modelsModeName(config)}
      onLeave={() => modes.switchMode('models')}
    />
  );
}

function SubscriptionModeBox({
  descriptionId,
  modelsName,
  onLeave,
}: {
  descriptionId: string;
  /** What the other mode runs on, where one name covers it. */
  modelsName: string | null;
  onLeave: () => void;
}) {
  const t = useT();
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className="mt-5 min-w-0 space-y-1 rounded-xl border border-border p-4"
    >
      <h2 id={headingId} className="text-sm font-medium text-foreground">
        {t('subscription.modeTitle')}
      </h2>
      <p id={descriptionId} className="text-sm leading-6 text-muted">
        {modelsName
          ? t('subscription.modeDescriptionNamed', { name: modelsName })
          : t('subscription.modeDescription')}
      </p>
      <div className="flex flex-wrap gap-2 pt-2">
        {/* A name is the owner's or the deployment's, of any length: it wraps. */}
        <button
          type="button"
          className="ui-button ui-button-secondary min-h-11 max-w-full break-words"
          onClick={onLeave}
        >
          {modelsName
            ? t('subscription.modeLeaveNamed', { name: modelsName })
            : t('subscription.modeLeave')}
        </button>
      </div>
    </section>
  );
}
