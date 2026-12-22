'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { forgetKeptSignIn, type KeptSignIn, listKeptSignIns } from '@/lib/api/subscriptionLogins';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** The `data-focus` of the line that says none is kept now, and of each Forget. */
const NONE = 'none';
const forgetOf = (runtime: string) => `forget:${runtime}`;

/**
 * The agents whose sign-in this deployment keeps for the owner across their
 * chats: a section with one row each, Forget as the row's button. Nothing at
 * all where none is kept, or where the list cannot be read: the section is
 * only ever the way to forget one, and a chat's Terminal tab says when a
 * sign-in is kept. Once it has listed one, it stays when the last is
 * forgotten, to say none is kept now.
 */
export function KeptSignInsCard() {
  const t = useT();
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
  const card = useRef<HTMLDivElement>(null);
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
    <SettingsSection
      title={t('subscription.keptTitle')}
      description={kept.length ? t('subscription.keptDescription') : undefined}
    >
      <div ref={card}>
        {kept.length ? (
          <SettingsGroup as="ul">
            {kept.map((item, index) => (
              <SettingsRow
                key={item.runtime}
                as="li"
                plain
                title={t('subscription.keptItem', { agent: item.agent, account: item.account })}
              >
                <button
                  type="button"
                  data-focus={forgetOf(item.runtime)}
                  className="ui-button ui-button-secondary min-h-8 shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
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
              </SettingsRow>
            ))}
          </SettingsGroup>
        ) : (
          <SettingsGroup>
            <p
              role="status"
              data-focus={NONE}
              tabIndex={-1}
              className="px-4 py-3.5 text-[13px] leading-5 text-secondary outline-none"
            >
              {t('subscription.keptNone')}
            </p>
          </SettingsGroup>
        )}
        {failed ? (
          <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
            {t('subscription.keptForgetFailed')}
          </ErrorText>
        ) : null}
      </div>
    </SettingsSection>
  );
}
