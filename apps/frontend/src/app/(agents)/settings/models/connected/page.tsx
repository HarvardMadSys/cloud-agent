'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { useDocumentTitle } from '@/components/DocumentTitle';
import {
  callbackAlreadyUsed,
  markCallbackUsed,
  takeReturnPath,
} from '@/components/features/agents/githubReturn';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';
import { useModelSetup } from '@/components/features/settings/modelSetup';
import { ModelSetupProgress } from '@/components/features/settings/ModelSetupProgress';
import { showSetup } from '@/components/features/settings/runModelSetup';
import type { ModelSignInResult } from '@/lib/api/modelConnections';
import { finishModelSignIn } from '@/lib/api/modelSetup';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

type CallbackProblem =
  | 'modelSignIn.denied'
  | 'modelSignIn.missingState'
  | 'modelSignIn.missingCode';

function callbackProblem(
  params: { get(name: string): string | null } | null,
): CallbackProblem | null {
  // Never displayed as sent: anyone can write this link.
  if (params?.get('error')) return 'modelSignIn.denied';
  if (!params?.get('state')) return 'modelSignIn.missingState';
  if (!params?.get('code')) return 'modelSignIn.missingCode';
  return null;
}

/**
 * Where the model provider sends the owner back with a one-time code, exchanged once by the
 * server. A refresh or Back after it worked carries on instead of sending a spent code again.
 */
function ConnectedInner() {
  const t = useT();
  const router = useRouter();
  const params = useSearchParams();
  const started = useRef(false);
  // Translated as it is shown, so the effect below need not depend on `t`.
  const [error, setError] = useState<Message | null>(null);
  const [saved, setSaved] = useState<ModelSignInResult | null>(null);
  const code = params?.get('code') ?? '';
  const state = params?.get('state') ?? '';
  const problem = callbackProblem(params);
  const { setup } = useModelSetup();
  const usable = setup?.progress.stage === 'models' && setup.progress.saved.length > 0;
  const mounted = useMountedRef();

  useEffect(() => {
    // Strict Mode replays effects in development, and a state works once.
    if (started.current) return;
    started.current = true;
    if (problem) {
      setError({ key: problem });
      return;
    }
    const back = () => router.replace(takeReturnPath() ?? SETTINGS_PATHS.models);
    if (callbackAlreadyUsed(state)) {
      back();
      return;
    }
    showSetup(false, false, (tell) =>
      finishModelSignIn(code, state, (progress) => {
        if (progress.stage === 'models' && progress.saved.length) markCallbackUsed(state);
        tell(progress);
      }),
    )
      .then((result) => {
        markCallbackUsed(state);
        // An owner who went on with the first model is not taken from where they are.
        if (!mounted.current) return;
        if (result?.skipped_models.length) setSaved(result);
        else back();
      })
      .catch((cause: unknown) => setError(failure(cause, 'modelSignIn.finishFailed')));
  }, [code, mounted, problem, router, state]);

  if (error) {
    return (
      <ScreenMessage
        title={t('modelSignIn.failedTitle')}
        alert
        actions={
          <Link href={SETTINGS_PATHS.models} className="ui-button ui-button-secondary">
            {t('modelSignIn.back')}
          </Link>
        }
      >
        {say(t, error)}
      </ScreenMessage>
    );
  }

  if (saved) {
    return (
      <ScreenMessage
        title={t('modelSignIn.savedTitle', { name: saved.connection.name })}
        actions={
          <button
            type="button"
            className="ui-button ui-button-primary"
            onClick={() => router.replace(takeReturnPath() ?? SETTINGS_PATHS.models)}
          >
            {t('modelSignIn.continue')}
          </button>
        }
      >
        {t('modelSignIn.skipped', { models: saved.skipped_models.join(', ') })}
      </ScreenMessage>
    );
  }

  return (
    <div className="flex h-full items-center justify-center p-4">
      {setup ? (
        <div className="w-full max-w-sm">
          <ModelSetupProgress setup={setup} />
          {/* Its room is kept, so nothing moves when it can be pressed. */}
          <div className="mt-5 h-10">
            {usable ? (
              <button
                type="button"
                className="ui-button ui-button-primary ui-enter"
                onClick={() => router.replace(takeReturnPath() ?? SETTINGS_PATHS.models)}
              >
                {t('modelSignIn.continue')}
              </button>
            ) : null}
          </div>
        </div>
      ) : (
        <LoadingLine>{t('modelSignIn.finishing')}</LoadingLine>
      )}
    </div>
  );
}

export default function ModelSignInCallbackPage() {
  useDocumentTitle({ key: 'settings.models.title' });
  return (
    <Suspense fallback={<div className="flex h-full items-center justify-center" />}>
      <ConnectedInner />
    </Suspense>
  );
}
