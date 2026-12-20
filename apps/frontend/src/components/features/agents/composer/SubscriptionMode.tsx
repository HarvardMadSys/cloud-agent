'use client';

import { useEffect, useId, useState } from 'react';
import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { listKeptSignIns } from '@/lib/api/subscriptionLogins';
import type { SubscriptionSignInTarget } from '../workspace/SubscriptionSignIn';
import { ModelNotices } from './ModelConnectionNotice';
import { chatSignIn, modelsModeName } from './providedModels';
import type { ComposerModes } from './useComposerMode';

// The new-task composer's own-subscription mode (`ComposerMode`), kept apart
// from the model connections nearly every task runs on: a quiet way in below
// the composer and, while the mode is on, a box above it saying what the agent
// runs on, where its sign-in happens, and the way back. The box names what the
// other mode runs on where one name covers it (`modelsModeName`), the
// deployment's provider for most owners, and says "a model connection" only
// where none does. Signing in comes before the agent starts: the box says so,
// for the agent chosen, unless the owner's sign-in to it is kept for their
// chats, which then start signed in.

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
  connectionId,
}: {
  config: AgentConfigApi | null;
  modes: Modes & Pick<ComposerModes, 'runtime'>;
  /** The source of the model chosen: a subscription's id in this mode. */
  connectionId?: string | null;
}) {
  const subscription = modes.mode === 'subscription';
  const signIn = subscription ? chatSignIn(config, connectionId, modes.runtime) : undefined;
  const signedIn = useKeptSignIn(signIn);
  if (!subscription) return <ModelNotices config={config} />;
  return (
    <SubscriptionModeBox
      descriptionId={modes.hintId}
      modelsName={modelsModeName(config)}
      signIn={signIn}
      signedIn={signedIn}
      onLeave={() => modes.switchMode('models')}
    />
  );
}

/**
 * Whether the owner's sign-in to the chosen agent is kept for their chats, so
 * that a new chat starts signed in. False until the list answers, and where it
 * cannot: the box then says sign-in comes first, which a kept sign-in only skips.
 */
function useKeptSignIn(signIn: SubscriptionSignInTarget | undefined): boolean {
  const runtime = signIn?.kept ? signIn.runtime : null;
  const [kept, setKept] = useState<{ runtime: string; signedIn: boolean } | null>(null);
  useEffect(() => {
    if (!runtime) return;
    const controller = new AbortController();
    listKeptSignIns(controller.signal)
      .then((list) =>
        setKept({ runtime, signedIn: list.some((entry) => entry.runtime === runtime) }),
      )
      .catch(() => {
        // Unknown: the box says sign-in comes first, which stays true enough.
      });
    return () => controller.abort();
  }, [runtime]);
  return runtime !== null && kept?.runtime === runtime && kept.signedIn;
}

function SubscriptionModeBox({
  descriptionId,
  modelsName,
  signIn,
  signedIn,
  onLeave,
}: {
  descriptionId: string;
  /** What the other mode runs on, where one name covers it. */
  modelsName: string | null;
  /** The agent chosen and the account it signs in to, once a model is chosen. */
  signIn: SubscriptionSignInTarget | undefined;
  /** The owner's sign-in to that agent is kept for their chats. */
  signedIn: boolean;
  onLeave: () => void;
}) {
  const t = useT();
  const headingId = useId();
  const names = signIn ? { agent: signIn.agent, account: signIn.account } : null;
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
          : t('subscription.modeDescription')}{' '}
        {names
          ? t(signedIn ? 'subscription.modeSignedIn' : 'subscription.modeSignInFirstNamed', names)
          : t('subscription.modeSignInFirst')}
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
