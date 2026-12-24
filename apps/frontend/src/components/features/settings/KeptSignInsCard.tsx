'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { forgetKeptSignIn, type KeptSignIn } from '@/lib/api/subscriptionLogins';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';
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
  const { busy, error, run } = useAction(() => t('subscription.keptForgetFailed'));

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

  const card = useRef<HTMLDivElement>(null);
  const refocus = useRefocus(card);

  if (!kept) return null;

  const forget = async (runtime: string, next?: string) => {
    await forgetKeptSignIn(runtime);
    outdated.current = true;
    const without = (list: KeptSignIn[]) => list.filter((item) => item.runtime !== runtime);
    setKept((current) => current && without(current));
    keptSignIns.keep(account, without(keptSignIns.last(account) ?? kept));
    refocus(next ? forgetOf(next) : NONE);
  };

  return (
    <SettingsSection title={t('subscription.keptTitle')} about={t('subscription.keptDescription')}>
      <div ref={card}>
        <SettingsGroup as="ul" rows={kept.map((item) => item.runtime)}>
          {kept.length === 0 ? (
            <li>
              <p
                role="status"
                data-focus={NONE}
                tabIndex={-1}
                className="px-4 py-3.5 text-[13px] leading-5 text-secondary outline-none"
              >
                {t('subscription.keptNone')}
              </p>
            </li>
          ) : null}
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
                className="ui-button ui-button-secondary ui-button-held shrink-0"
                aria-disabled={busy}
                aria-label={t('subscription.keptForgetLabel', {
                  agent: item.agent,
                  account: item.account,
                })}
                onClick={() =>
                  void run(() =>
                    forget(item.runtime, (kept[index + 1] ?? kept[index - 1])?.runtime),
                  )
                }
              >
                {t('subscription.keptForget')}
              </button>
            </SettingsRow>
          ))}
        </SettingsGroup>
        {error ? (
          <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
            {error}
          </ErrorText>
        ) : null}
      </div>
    </SettingsSection>
  );
}
