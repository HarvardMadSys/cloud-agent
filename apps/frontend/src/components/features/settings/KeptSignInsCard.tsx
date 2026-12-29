'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useRead } from '@/components/providers/useRead';
import { subscriptionSources } from '@/components/features/agents/models/providedModels';
import { ErrorText } from '@/components/ui/ErrorText';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import { forgetKeptSignIn, type SubscriptionState } from '@/lib/api/subscriptionLogins';
import { subscribeKeptSignInsChanged } from '@/lib/api/subscriptionSignInEvents';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';
import {
  PreTaskSignInDialog,
  type PreTaskSignInTarget,
} from '../agents/workspace/PreTaskSignInDialog';
import { SettingsGroup, SettingsSection } from '@/components/ui/SettingsRows';
import { subscriptionState } from '@/components/features/agents/accountReads';
import { useQuotaClock } from './SubscriptionQuotaBars';
import { SubscriptionRow, type SubscriptionEntry } from './SubscriptionRow';
import { SUBSCRIPTIONS_ANCHOR } from '@/lib/appPaths';
import '@/lib/i18n/dictionaries/keptSignIns';

const NONE = 'none';
const UNREAD: SubscriptionState = { kept: [], snapshots: [] };

/**
 * Subscription sign-ins on Settings → Models: lists every offered vendor subscription so owners
 * can connect kept-login agents (Codex, Grok Build, Muse Code) upfront, forget existing sign-ins,
 * see passive account & remaining quota snapshots, and see why per-task agents (Claude Code,
 * Antigravity) keep credentials only in sandbox memory. When no subscription is offered and none
 * was ever kept, renders nothing.
 */
export function KeptSignInsCard({ config = null }: { config?: AgentConfigApi | null }) {
  const t = useT();
  const now = useQuotaClock();
  const account = useSignedInAccount();
  const { data, refresh, replace } = useRead(subscriptionState, []);
  const { kept, snapshots } = data ?? UNREAD;
  // Once the card has listed a sign-in of the account it stays, also when that one is forgotten.
  const [listedFor, setListedFor] = useState<string | null>(null);
  const reader = account ?? '';
  if (kept.length > 0 && listedFor !== reader) setListedFor(reader);
  const listed = listedFor === reader;
  const [signInTarget, setSignInTarget] = useState<PreTaskSignInTarget | null>(null);
  const { busy, error, run } = useAction(() => t('subscription.keptForgetFailed'));

  /**
   * While this card forgets one, whether that was announced. The card knows what is left, so it
   * reads again only after it has kept that.
   */
  const own = useRef<{ announced: boolean } | null>(null);
  /** After a change made elsewhere: what was kept is from before it. */
  const reread = useCallback(() => {
    subscriptionState.forget(account);
    void refresh();
  }, [account, refresh]);
  useEffect(
    () =>
      subscribeKeptSignInsChanged(() => {
        if (own.current) own.current.announced = true;
        else reread();
      }),
    [reread],
  );

  const card = useRef<HTMLDivElement>(null);
  const refocus = useRefocus(card);

  const offeredSources = useMemo(() => subscriptionSources(config), [config]);
  const snapshotByRuntime = useMemo(
    () => new Map(snapshots.map((snapshot) => [snapshot.runtime, snapshot])),
    [snapshots],
  );
  const entries = useMemo<SubscriptionEntry[]>(() => {
    const signedSet = new Set(kept.map((item) => item.runtime));
    const keepableSet = new Set(config?.kept_sign_in_runtimes ?? []);
    const byRuntime = new Map<string, SubscriptionEntry>();

    for (const source of offeredSources) {
      const runtime = Object.values(source.model_runtimes).flat()[0];
      if (!runtime || byRuntime.has(runtime)) continue;
      byRuntime.set(runtime, {
        runtime,
        agent: source.agent,
        account: source.name,
        keepable: keepableSet.has(runtime),
        offered: true,
        signedIn: signedSet.has(runtime),
      });
    }
    for (const item of kept) {
      if (byRuntime.has(item.runtime)) continue;
      byRuntime.set(item.runtime, {
        runtime: item.runtime,
        agent: item.agent,
        account: item.account,
        keepable: true,
        offered: false,
        signedIn: true,
      });
    }
    return [...byRuntime.values()];
  }, [config, kept, offeredSources]);

  const visible = listed || entries.length > 0;
  useEffect(() => {
    if (!visible || window.location.hash !== SUBSCRIPTIONS_ANCHOR) return;
    document.getElementById(SUBSCRIPTIONS_ANCHOR.slice(1))?.scrollIntoView?.({ block: 'start' });
  }, [visible]);

  if (!visible) return null;

  const forget = async (runtime: string, nextForget?: string) => {
    const change = { announced: false };
    own.current = change;
    try {
      await forgetKeptSignIn(runtime);
    } catch (cause) {
      // This one changed nothing, so the change announced was made elsewhere.
      if (change.announced) reread();
      throw cause;
    } finally {
      own.current = null;
    }
    const others = (item: { runtime: string }) => item.runtime !== runtime;
    const left = ({ kept, snapshots }: SubscriptionState) => ({
      kept: kept.filter(others),
      snapshots: snapshots.filter(others),
    });
    // Also where what is kept is out of date: the account menu shows it until the next answer.
    subscriptionState.keep(account, left(subscriptionState.last(account) ?? data ?? UNREAD));
    replace((old) => left(old ?? UNREAD));
    if (change.announced) void refresh();
    const staysListed = offeredSources.some((source) =>
      Object.values(source.model_runtimes).flat().includes(runtime),
    );
    refocus(staysListed ? runtime : (nextForget ?? NONE));
  };

  const signedEntries = entries.filter((entry) => entry.keepable && entry.signedIn);

  return (
    <SettingsSection
      id={SUBSCRIPTIONS_ANCHOR.slice(1)}
      title={t('subscription.keptTitle')}
      about={t('subscription.keptDescription')}
    >
      <div ref={card}>
        <SettingsGroup as="ul" rows={entries.map((item) => item.runtime)}>
          {entries.length === 0 ? (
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
          {entries.map((item) => {
            const signedIndex = signedEntries.findIndex((entry) => entry.runtime === item.runtime);
            const nextSigned =
              signedIndex >= 0
                ? (signedEntries[signedIndex + 1] ?? signedEntries[signedIndex - 1])?.runtime
                : undefined;
            return (
              <SubscriptionRow
                key={`${item.runtime}:${item.signedIn}`}
                item={item}
                snapshot={snapshotByRuntime.get(item.runtime)}
                now={now}
                busy={busy}
                onSignIn={() =>
                  setSignInTarget({
                    runtime: item.runtime,
                    agent: item.agent,
                    account: item.account,
                  })
                }
                onForget={() => void run(() => forget(item.runtime, nextSigned))}
              />
            );
          })}
        </SettingsGroup>
        {error ? (
          <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
            {error}
          </ErrorText>
        ) : null}
      </div>
      <PreTaskSignInDialog target={signInTarget} onClose={() => setSignInTarget(null)} />
    </SettingsSection>
  );
}
