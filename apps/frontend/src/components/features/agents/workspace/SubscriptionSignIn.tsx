'use client';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';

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

/** Nothing for a chat on a model connection. */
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
  const label = t('subscription.signIn', { account: signIn.account });
  return (
    <div className="mb-2 shrink-0 rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 px-3 py-2 text-xs leading-5 text-gray-600 dark:text-gray-300">
      <p>
        {t(SIGN_IN_STEPS[signIn.runtime] ?? 'subscription.signInOther')}{' '}
        {signIn.kept ? `${t('subscription.signInKept')} ` : null}
        <About name={label}>
          <p>
            {t(signIn.kept ? 'subscription.signInHintKept' : 'subscription.signInHint', {
              agent: signIn.agent,
              account: signIn.account,
            })}
          </p>
        </About>
      </p>
      <button
        type="button"
        onClick={() => {
          if (!busy) onSignIn();
        }}
        disabled={!canCreate}
        aria-disabled={busy}
        aria-busy={busy}
        className="ui-button ui-button-primary mt-2 text-[13px] ui-button-held"
      >
        {label}
      </button>
    </div>
  );
}
