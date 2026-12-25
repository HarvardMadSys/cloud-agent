'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Badge } from '@/components/ui/Badge';
import { ErrorText } from '@/components/ui/ErrorText';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import { forgetKeptSignIn, type KeptSignIn } from '@/lib/api/subscriptionLogins';
import { subscribeKeptSignInsChanged } from '../agents/composer/subscriptionSignInEvents';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';
import {
  PreTaskSignInDialog,
  type PreTaskSignInTarget,
} from '../agents/workspace/PreTaskSignInDialog';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { keptSignIns } from './settingsReads';
import '@/lib/i18n/dictionaries/keptSignIns';

const NONE = 'none';
const forgetOf = (runtime: string) => `forget:${runtime}`;
const signInOf = (runtime: string) => `signin:${runtime}`;
const listed = (kept: KeptSignIn[] | null) => (kept?.length ? kept : null);

interface SubscriptionEntry {
  runtime: string;
  agent: string;
  account: string;
  keepable: boolean;
  signedIn: boolean;
}

function subscriptionRowDescription(
  item: SubscriptionEntry,
  hasOfferedSources: boolean,
  t: ReturnType<typeof useT>,
): string | undefined {
  if (!hasOfferedSources) return undefined;
  if (!item.keepable) return t('subscription.keptPerTaskNote');
  const key = item.signedIn ? 'subscription.keptSignedInNote' : 'subscription.keptNotSignedInNote';
  return t(key, { agent: item.agent });
}

function SubscriptionRow({
  item,
  hasOfferedSources,
  busy,
  onSignIn,
  onForget,
}: {
  item: SubscriptionEntry;
  hasOfferedSources: boolean;
  busy: boolean;
  onSignIn: () => void;
  onForget: () => void;
}) {
  const t = useT();
  const description = subscriptionRowDescription(item, hasOfferedSources, t);

  return (
    <SettingsRow
      as="li"
      plain
      title={t('subscription.keptItem', { agent: item.agent, account: item.account })}
      description={description}
    >
      {!item.keepable ? (
        <Badge tone="neutral">{t('subscription.perTaskSignIn')}</Badge>
      ) : item.signedIn ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {hasOfferedSources ? (
            <>
              <Badge tone="accent">{t('subscription.signedIn')}</Badge>
              <button
                type="button"
                data-focus={signInOf(item.runtime)}
                className="ui-button ui-button-secondary ui-button-held shrink-0"
                aria-disabled={busy}
                onClick={() => {
                  if (!busy) onSignIn();
                }}
              >
                {t('subscription.signInAgain')}
              </button>
            </>
          ) : null}
          <button
            type="button"
            data-focus={forgetOf(item.runtime)}
            className="ui-button ui-button-secondary ui-button-held shrink-0"
            aria-disabled={busy}
            aria-label={t('subscription.keptForgetLabel', {
              agent: item.agent,
              account: item.account,
            })}
            onClick={onForget}
          >
            {t('subscription.keptForget')}
          </button>
        </div>
      ) : (
        <button
          type="button"
          data-focus={signInOf(item.runtime)}
          className="ui-button ui-button-primary shrink-0"
          onClick={onSignIn}
        >
          {t('subscription.signIn', { account: item.account })}
        </button>
      )}
    </SettingsRow>
  );
}

/**
 * Subscription sign-ins on Settings → Models: lists every offered vendor subscription so owners
 * can connect kept-login agents (Codex, Grok Build, Muse Code) upfront, forget existing sign-ins,
 * and see why per-task agents (Claude Code, Antigravity) keep credentials only in sandbox memory.
 * When no subscription is offered and none was ever kept, renders nothing.
 */
export function KeptSignInsCard({ config = null }: { config?: AgentConfigApi | null }) {
  const t = useT();
  const account = useSignedInAccount();
  const [kept, setKept] = useState<KeptSignIn[] | null>(() => listed(keptSignIns.last(account)));
  const [signInTarget, setSignInTarget] = useState<PreTaskSignInTarget | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const { busy, error, run } = useAction(() => t('subscription.keptForgetFailed'));

  /** A read sent before a sign-in was forgotten would bring it back. */
  const outdated = useRef(false);

  useEffect(() => {
    if (typeof subscribeKeptSignInsChanged !== 'function') return;
    return subscribeKeptSignInsChanged(() => setRefreshTick((tick) => tick + 1));
  }, []);

  useEffect(() => {
    outdated.current = false;
    const promise = refreshTick > 0 ? keptSignIns.reread(account) : keptSignIns.read(account);
    promise
      .then((list) => {
        if (!outdated.current) {
          setKept((current) => (current !== null ? list : listed(list)));
        }
      })
      .catch(() => {});
    return () => {
      outdated.current = true;
    };
  }, [account, refreshTick]);

  const card = useRef<HTMLDivElement>(null);
  const refocus = useRefocus(card);

  const offeredSources = useMemo(() => config?.subscription_sources ?? [], [config]);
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
        signedIn: true,
      });
    }
    return [...byRuntime.values()];
  }, [config, kept, offeredSources]);

  if (kept === null && entries.length === 0) return null;

  const forget = async (runtime: string, nextForget?: string) => {
    await forgetKeptSignIn(runtime);
    outdated.current = true;
    const without = (list: KeptSignIn[]) => list.filter((item) => item.runtime !== runtime);
    setKept((current) => (current ? without(current) : []));
    keptSignIns.keep(account, without(keptSignIns.last(account) ?? kept ?? []));
    const staysListed = offeredSources.some((source) =>
      Object.values(source.model_runtimes).flat().includes(runtime),
    );
    refocus(nextForget ? forgetOf(nextForget) : staysListed ? signInOf(runtime) : NONE);
  };

  const signedEntries = entries.filter((entry) => entry.keepable && entry.signedIn);

  return (
    <SettingsSection title={t('subscription.keptTitle')} about={t('subscription.keptDescription')}>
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
                key={item.runtime}
                item={item}
                hasOfferedSources={offeredSources.length > 0}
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
