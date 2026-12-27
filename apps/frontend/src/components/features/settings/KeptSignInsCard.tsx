'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { subscriptionSources } from '../agents/composer/providedModels';
import { ErrorText } from '@/components/ui/ErrorText';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import {
  forgetKeptSignIn,
  type KeptSignIn,
  type SubscriptionSnapshot,
} from '@/lib/api/subscriptionLogins';
import { subscribeKeptSignInsChanged } from '../agents/composer/subscriptionSignInEvents';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';
import {
  PreTaskSignInDialog,
  type PreTaskSignInTarget,
} from '../agents/workspace/PreTaskSignInDialog';
import { SettingsGroup, SettingsSection } from './layout';
import { subscriptionState } from './settingsReads';
import { useQuotaClock } from './SubscriptionQuotaBars';
import { SubscriptionRow, type SubscriptionEntry } from './SubscriptionRow';
import { SUBSCRIPTIONS_ANCHOR } from './navigation';
import '@/lib/i18n/dictionaries/keptSignIns';

const NONE = 'none';
const listed = (kept: KeptSignIn[] | null) => (kept?.length ? kept : null);

/**
 * Subscription sign-ins on Settings → Models: lists every offered vendor subscription so owners
 * can connect kept-login agents (Codex, Grok Build, Muse Code) upfront, forget existing sign-ins,
 * see passive account & remaining quota snapshots, and see why per-task agents (Claude Code,
 * Antigravity) keep credentials only in sandbox memory. When no subscription is offered and none
 * was ever kept, renders nothing.
 */
export function KeptSignInsCard({ config = null }: { config?: AgentConfigApi | null }) {
  const t = useT();
  const account = useSignedInAccount();
  const now = useQuotaClock();
  const [kept, setKept] = useState<KeptSignIn[] | null>(() =>
    listed(subscriptionState.last(account)?.kept ?? null),
  );
  const [snapshots, setSnapshots] = useState<SubscriptionSnapshot[]>(
    () => subscriptionState.last(account)?.snapshots ?? [],
  );
  const [signInTarget, setSignInTarget] = useState<PreTaskSignInTarget | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const { busy, error, run } = useAction(() => t('subscription.keptForgetFailed'));

  /** A read sent before a sign-in was forgotten would bring it back. */
  const version = useRef(0);

  useEffect(() => subscribeKeptSignInsChanged(() => setRefreshTick((tick) => tick + 1)), []);

  useEffect(() => {
    const requested = ++version.current;
    const promise =
      refreshTick > 0 ? subscriptionState.reread(account) : subscriptionState.read(account);
    promise
      .then((state) => {
        if (requested !== version.current) return;
        setKept((current) => (current !== null ? state.kept : listed(state.kept)));
        setSnapshots(state.snapshots);
      })
      .catch(() => {});
    return () => {
      version.current += 1;
    };
  }, [account, refreshTick]);

  const card = useRef<HTMLDivElement>(null);
  const refocus = useRefocus(card);

  const offeredSources = useMemo(() => subscriptionSources(config), [config]);
  const snapshotByRuntime = useMemo(
    () => new Map(snapshots.map((snapshot) => [snapshot.runtime, snapshot])),
    [snapshots],
  );
  const entries = useMemo<SubscriptionEntry[]>(() => {
    const signedSet = new Set((kept ?? []).map((item) => item.runtime));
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
    for (const item of kept ?? []) {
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

  const visible = kept !== null || entries.length > 0;
  useEffect(() => {
    if (!visible || window.location.hash !== SUBSCRIPTIONS_ANCHOR) return;
    document.getElementById(SUBSCRIPTIONS_ANCHOR.slice(1))?.scrollIntoView?.({ block: 'start' });
  }, [visible]);

  if (!visible) return null;

  const forget = async (runtime: string, nextForget?: string) => {
    await forgetKeptSignIn(runtime);
    version.current += 1;
    const withoutKept = (list: KeptSignIn[]) => list.filter((item) => item.runtime !== runtime);
    const withoutSnap = (list: SubscriptionSnapshot[]) =>
      list.filter((item) => item.runtime !== runtime);
    const latest = subscriptionState.last(account);
    const nextKept = withoutKept(latest?.kept ?? kept ?? []);
    const nextSnapshots = withoutSnap(latest?.snapshots ?? snapshots);
    setKept((current) => (current ? withoutKept(current) : []));
    setSnapshots((current) => withoutSnap(current));
    subscriptionState.keep(account, { kept: nextKept, snapshots: nextSnapshots });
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
