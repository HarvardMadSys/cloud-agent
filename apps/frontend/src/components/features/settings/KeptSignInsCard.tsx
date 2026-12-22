'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { forgetKeptSignIn, type KeptSignIn, listKeptSignIns } from '@/lib/api/subscriptionLogins';
import { ErrorText } from '@/components/ui/ErrorText';

/** The `data-focus` of the line that says none is kept now, and of each Forget. */
const NONE = 'none';
const forgetOf = (runtime: string) => `forget:${runtime}`;

/**
 * The agents whose sign-in this deployment keeps for the owner across their
 * chats, each with Forget. Nothing at all where none is kept, or where the
 * list cannot be read: the card is only ever the way to forget one, and a
 * chat's Terminal tab says when a sign-in is kept. Once it has listed one, it
 * stays when the last is forgotten, to say none is kept now.
 */
export function KeptSignInsCard() {
  const t = useT();
  const headingId = useId();
  const [kept, setKept] = useState<KeptSignIn[] | null>(null);
  const [forgetting, setForgetting] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    listKeptSignIns(controller.signal)
      .then((list) => setKept(list.length ? list : null))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  // Forget is marked aria-disabled while a sign-in is forgotten, not disabled:
  // a browser takes focus from a disabled button, the one just pressed. Once
  // its row is gone, focus moves to the next row's Forget, else the one
  // before, else the line that says none is kept: the `data-focus` named here.
  // Focus the owner moved elsewhere meanwhile stays.
  const card = useRef<HTMLElement>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  useEffect(() => {
    if (refocus === null) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const targets = card.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [];
    [...targets].find((target) => target.dataset.focus === refocus)?.focus();
  }, [refocus]);

  if (!kept) return null;

  const forget = async (runtime: string, next?: string) => {
    if (forgetting !== null) return;
    setForgetting(runtime);
    setFailed(false);
    try {
      await forgetKeptSignIn(runtime);
      setKept((current) => current?.filter((item) => item.runtime !== runtime) ?? null);
      setRefocus(next ? forgetOf(next) : NONE);
    } catch {
      setFailed(true);
    } finally {
      setForgetting(null);
    }
  };

  return (
    <section
      ref={card}
      aria-labelledby={headingId}
      className="ui-card mt-4 min-w-0 bg-surface px-4 py-3 sm:px-5"
    >
      <h2 id={headingId} className="text-sm font-medium text-foreground">
        {t('subscription.keptTitle')}
      </h2>
      {kept.length ? (
        <>
          <p className="mt-1 text-sm leading-6 text-secondary">
            {t('subscription.keptDescription')}
          </p>
          <ul className="mt-2 divide-y divide-border">
            {kept.map((item, index) => (
              <li
                key={item.runtime}
                className="flex min-h-11 items-center justify-between gap-3 py-2"
              >
                <span className="min-w-0 text-sm text-foreground">
                  {t('subscription.keptItem', { agent: item.agent, account: item.account })}
                </span>
                <button
                  type="button"
                  data-focus={forgetOf(item.runtime)}
                  className="ui-button ui-button-secondary min-h-11 shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
                  aria-disabled={forgetting !== null}
                  aria-label={t('subscription.keptForgetLabel', {
                    agent: item.agent,
                    account: item.account,
                  })}
                  onClick={() =>
                    void forget(item.runtime, (kept[index + 1] ?? kept[index - 1])?.runtime)
                  }
                >
                  {t('subscription.keptForget')}
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p
          role="status"
          data-focus={NONE}
          tabIndex={-1}
          className="mt-1 text-sm leading-6 text-secondary outline-none"
        >
          {t('subscription.keptNone')}
        </p>
      )}
      {failed ? (
        <ErrorText role="alert" className="mt-2 text-sm">
          {t('subscription.keptForgetFailed')}
        </ErrorText>
      ) : null}
    </section>
  );
}
