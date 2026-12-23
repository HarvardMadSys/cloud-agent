'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { forgetKeptSignIn, type KeptSignIn } from '@/lib/api/subscriptionLogins';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { keptSignIns } from './settingsReads';

const NONE = 'none';
const forgetOf = (runtime: string) => `forget:${runtime}`;
const listed = (kept: KeptSignIn[] | null) => (kept?.length ? kept : null);

/**
 * The agents whose sign-in this deployment keeps for the owner across chats, each with Forget.
 * Renders nothing while none was ever listed or the list cannot be read.
 */
export function KeptSignInsCard() {
  const t = useT();
  const account = useSignedInAccount();
  const [kept, setKept] = useState(() => listed(keptSignIns.last(account)));
  const [forgetting, setForgetting] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  /** A read sent before a sign-in was forgotten would bring it back. */
  const outdated = useRef(false);
  useEffect(() => {
    outdated.current = false;
    keptSignIns
      .read(account)
      .then((list) => {
        if (!outdated.current) setKept(listed(list));
      })
      .catch(() => {});
    return () => {
      outdated.current = true;
    };
  }, [account]);

  // Forget is aria-disabled, not disabled, so it keeps focus. Once its row is gone, focus moves to
  // the `data-focus` named here, unless the owner moved it.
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
      outdated.current = true;
      const without = (list: KeptSignIn[]) => list.filter((item) => item.runtime !== runtime);
      setKept((current) => current && without(current));
      keptSignIns.keep(account, without(keptSignIns.last(account) ?? kept));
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
