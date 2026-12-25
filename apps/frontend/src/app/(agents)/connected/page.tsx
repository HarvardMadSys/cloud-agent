'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { finishConnection, type ConnectOutcome } from '@/components/features/agents/connectReturn';
import { connectUrl, leaveFor } from '@/components/features/agents/githubAccess';
import { callbackAlreadyUsed, takeReturnPath } from '@/components/features/agents/githubReturn';
import { useT } from '@/components/providers';
import type { AgentIntegrationProvider } from '@/lib/api/agents';
import { describeProviderAuthorizationFailure } from '@/lib/authorizationOutcome';
import { say } from '@/lib/i18n/translate';
import { leaving, useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { ErrorText } from '@/components/ui/ErrorText';
import { ScreenMessage } from '@/components/ui/ScreenMessage';
import '@/lib/i18n/dictionaries/integrations';

/** How long the way back may take before a plain link to it is offered. */
const STILL_HERE_MS = 3_000;

/** Goes to the provider for a new authorization: the one that brought the owner here is spent. */
function ConnectAgain({
  provider,
  label,
  children,
}: {
  provider: AgentIntegrationProvider;
  label: string;
  /** The other way on, beside it. */
  children: ReactNode;
}) {
  const router = useRouter();
  const { busy, error, run } = useAction();
  const again = () =>
    run(async () => {
      const url = await connectUrl(provider);
      if (!url) {
        router.push('/settings/integrations');
        return;
      }
      leaveFor(url);
      await leaving();
    });
  return (
    <>
      <button
        type="button"
        aria-disabled={Boolean(busy)}
        onClick={() => void again()}
        className="ui-button ui-button-primary ui-button-held"
      >
        {label}
      </button>
      {children}
      {error ? (
        <ErrorText role="alert" className="w-full text-[13px] leading-5">
          {error}
        </ErrorText>
      ) : null}
    </>
  );
}

/** What stands while the page works, and while the router takes the owner back. */
function Progress({ name, to }: { name: string; to: string | null }) {
  const t = useT();
  const [stillHere, setStillHere] = useState(false);
  useEffect(() => {
    if (!to) return undefined;
    const timer = setTimeout(() => setStillHere(true), STILL_HERE_MS);
    return () => clearTimeout(timer);
  }, [to]);
  return (
    <div className="flex h-full flex-col items-center justify-center gap-4">
      <p role="status" className="text-sm text-secondary">
        {t(to ? 'integrations.connectedNotice' : 'integrations.return.connecting', { name })}
      </p>
      {to && stillHere ? (
        // The browser's own navigation: the router's is what did not arrive.
        <a href={to} className="ui-button ui-button-primary">
          {t('integrations.return.continue')}
        </a>
      ) : null}
    </div>
  );
}

function ConnectedInner() {
  const t = useT();
  const router = useRouter();
  const params = useSearchParams();
  const started = useRef(false);
  const mounted = useMountedRef();
  const [outcome, setOutcome] = useState<ConnectOutcome | null>(null);
  const [to, setTo] = useState<string | null>(null);
  const provider: AgentIntegrationProvider =
    params?.get('provider') === 'gitlab' ? 'gitlab' : 'github';
  const name = provider === 'gitlab' ? 'GitLab' : 'GitHub';
  const code = params?.get('code') ?? null;
  const state = params?.get('state') ?? null;
  const setup = params?.get('setup_action') ?? null;
  const installation = params?.get('installation_id') ?? null;
  // Never displayed as sent: anyone can write this link.
  const oauthError = params?.get('error');
  const oauthErrorDescription = params?.get('error_description');
  const oauthFailed = Boolean(oauthError || oauthErrorDescription);

  /** Back to where the trip began, or to Integrations, which says what was connected. */
  const goBack = useCallback(
    (connected: boolean) => {
      const back = provider === 'github' ? takeReturnPath() : null;
      const path = back ?? `/settings/integrations?connected=${provider}`;
      if (back && connected) toast.success(t('integrations.connectedNotice', { name }));
      setOutcome(null);
      setTo(path);
      router.replace(path);
    },
    [name, provider, router, t],
  );

  useEffect(() => {
    // Strict Mode replays effects in development, and an OAuth state works once.
    if (started.current) return;
    started.current = true;
    if (oauthFailed) return;
    // Back from GitHub or a refresh: the code is spent, so carry on instead.
    if (state && callbackAlreadyUsed(state)) {
      goBack(false);
      return;
    }
    void finishConnection({ provider, code, state, setup, installation }).then((ended) => {
      if (!mounted.current) return;
      if (ended.kind === 'connected') goBack(true);
      // The return path stays noted: installing, or connecting again, comes back through this page.
      else setOutcome(ended);
    });
  }, [code, goBack, installation, mounted, oauthFailed, provider, setup, state]);

  const reason = oauthFailed
    ? describeProviderAuthorizationFailure(t, name, oauthError, oauthErrorDescription)
    : outcome?.kind === 'failed' && say(t, outcome.message);
  if (reason) {
    return (
      <ScreenMessage
        title={t('integrations.return.failedTitle', { name })}
        alert
        actions={
          <ConnectAgain provider={provider} label={t('integrations.return.tryAgain')}>
            <Link href="/settings/integrations" className="ui-button ui-button-secondary">
              {t('integrations.return.back')}
            </Link>
          </ConnectAgain>
        }
      >
        {reason}
      </ScreenMessage>
    );
  }
  if (!outcome || outcome.kind === 'failed') return <Progress name={name} to={to} />;
  return <NextStep outcome={outcome} onLeave={() => goBack(false)} />;
}

/** GitHub is connected, and something is left to do there. */
function NextStep({ outcome, onLeave }: { outcome: ConnectOutcome; onLeave: () => void }) {
  const t = useT();
  if (outcome.kind === 'requested') {
    return (
      <ScreenMessage
        title={t('integrations.return.requestedTitle')}
        actions={
          <button type="button" onClick={onLeave} className="ui-button ui-button-primary">
            {t('integrations.return.continue')}
          </button>
        }
      >
        {t('integrations.return.requestedBody')}
      </ScreenMessage>
    );
  }
  const notNow = (
    <button type="button" onClick={onLeave} className="ui-button ui-button-ghost">
      {t('integrations.return.notNow')}
    </button>
  );
  if (outcome.kind !== 'install') {
    return (
      <ScreenMessage
        title={t('integrations.return.unlistedTitle')}
        actions={
          <ConnectAgain provider="github" label={t('integrations.return.checkAgain')}>
            {notNow}
          </ConnectAgain>
        }
      >
        {t('integrations.return.unlistedBody')}
      </ScreenMessage>
    );
  }
  // A member of an organization that installed the App has its repositories already; their own need
  // an installation of their own.
  const own = outcome.alreadyReaches;
  return (
    <ScreenMessage
      title={t(own ? 'integrations.return.ownRepos' : 'integrations.return.installTitle')}
      actions={
        <>
          <a href={outcome.url} className="ui-button ui-button-primary">
            {t(own ? 'integrations.return.installOwn' : 'integrations.return.install')}
          </a>
          {notNow}
        </>
      }
    >
      {t(own ? 'integrations.return.ownReposBody' : 'integrations.return.installBody')}
    </ScreenMessage>
  );
}

export default function AgentsConnectedPage() {
  useDocumentTitle({ key: 'settings.integrations' });
  return (
    <Suspense fallback={<div className="flex h-full items-center justify-center" />}>
      <ConnectedInner />
    </Suspense>
  );
}
