'use client';

import { useEffect, useId, useState } from 'react';
import { useT } from '@/components/providers';
import { forgetKeptSignIn, type KeptSignIn, listKeptSignIns } from '@/lib/api/subscriptionLogins';

/**
 * The agents whose sign-in this deployment keeps for the owner across their
 * chats, each with Forget. Nothing at all where none is kept, or where the
 * list cannot be read: the card is only ever the way to forget one, and a
 * chat's Terminal tab says when a sign-in is kept.
 */
export function KeptSignInsCard() {
  const t = useT();
  const headingId = useId();
  const [kept, setKept] = useState<KeptSignIn[]>([]);
  const [forgetting, setForgetting] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    listKeptSignIns(controller.signal)
      .then(setKept)
      .catch(() => {});
    return () => controller.abort();
  }, []);

  if (kept.length === 0) return null;

  const forget = async (runtime: string) => {
    setForgetting(runtime);
    setFailed(false);
    try {
      await forgetKeptSignIn(runtime);
      setKept((current) => current.filter((item) => item.runtime !== runtime));
    } catch {
      setFailed(true);
    } finally {
      setForgetting(null);
    }
  };

  return (
    <section
      aria-labelledby={headingId}
      className="ui-card mt-4 min-w-0 bg-surface px-4 py-3 sm:px-5"
    >
      <h2 id={headingId} className="text-sm font-medium text-foreground">
        {t('subscription.keptTitle')}
      </h2>
      <p className="mt-1 text-sm leading-6 text-muted">{t('subscription.keptDescription')}</p>
      <ul className="mt-2 divide-y divide-border">
        {kept.map((item) => (
          <li key={item.runtime} className="flex min-h-11 items-center justify-between gap-3 py-2">
            <span className="min-w-0 text-sm text-foreground">
              {t('subscription.keptItem', { agent: item.agent, account: item.account })}
            </span>
            <button
              type="button"
              className="ui-button ui-button-secondary min-h-11 shrink-0"
              disabled={forgetting !== null}
              aria-label={t('subscription.keptForgetLabel', {
                agent: item.agent,
                account: item.account,
              })}
              onClick={() => void forget(item.runtime)}
            >
              {t('subscription.keptForget')}
            </button>
          </li>
        ))}
      </ul>
      {failed ? (
        <p role="alert" className="mt-2 text-sm text-status-error">
          {t('subscription.keptForgetFailed')}
        </p>
      ) : null}
    </section>
  );
}
