'use client';

import { useT } from '@/components/providers';

/** The agent and account a chat on its owner's own subscription signs in with. */
export interface SubscriptionSignInTarget {
  account: string;
  agent: string;
  runtime: string;
  /** Whether the deployment keeps the owner's sign-in to this agent for their other chats. */
  kept?: boolean;
}

/** The vendor's own steps, for the agents whose login this platform knows. */
const SIGN_IN_STEPS: Record<
  string,
  | 'subscription.signInClaude'
  | 'subscription.signInCodex'
  | 'subscription.signInGrok'
  | 'subscription.signInMuse'
  | 'subscription.signInAntigravity'
> = {
  'claude-code': 'subscription.signInClaude',
  codex: 'subscription.signInCodex',
  grok: 'subscription.signInGrok',
  muse: 'subscription.signInMuse',
  antigravity: 'subscription.signInAntigravity',
};

/**
 * The sign-in a chat on its owner's own subscription offers above its
 * terminals: what it is, the vendor's steps, and the button that opens a
 * terminal running the agent's own login as the chat's agent. Nothing for a
 * chat on a model connection.
 */
export function SubscriptionSignIn({
  signIn,
  canCreate,
  busy,
  onSignIn,
}: {
  signIn: SubscriptionSignInTarget | undefined;
  canCreate: boolean;
  busy: boolean;
  onSignIn: () => void;
}) {
  const t = useT();
  if (!signIn) return null;
  const steps = SIGN_IN_STEPS[signIn.runtime];
  return (
    <div className="mb-2 shrink-0 rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 px-3 py-2 text-xs leading-5 text-gray-600 dark:text-gray-300">
      <p>
        {t(signIn.kept ? 'subscription.signInHintKept' : 'subscription.signInHint', {
          agent: signIn.agent,
          account: signIn.account,
        })}
      </p>
      {steps ? <p>{t(steps)}</p> : null}
      <button
        type="button"
        onClick={onSignIn}
        disabled={!canCreate || busy}
        className="mt-2 inline-flex items-center rounded-md bg-gray-900 dark:bg-gray-100 px-3 py-1.5 text-xs font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white disabled:opacity-50"
      >
        {t('subscription.signIn', { account: signIn.account })}
      </button>
    </div>
  );
}
