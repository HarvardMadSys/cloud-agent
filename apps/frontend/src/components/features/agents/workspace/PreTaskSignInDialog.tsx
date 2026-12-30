'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { tellNimbo } from '@/components/features/profile/nimboNews';
import {
  cancelPreTaskSignIn,
  completePreTaskSignIn,
  sendPreTaskSignInInput,
  startPreTaskSignIn,
  streamPreTaskSignIn,
} from '@/lib/api/preTaskSignIn';
import { notifyKeptSignInsChanged } from '@/lib/api/subscriptionSignInEvents';
import { failure, say } from '@/lib/i18n/translate';
import '@/lib/i18n/dictionaries/guidedSignIn';
import { GuidedSignInCard, type GuidedSignInStatus } from './GuidedSignInCard';

export interface PreTaskSignInTarget {
  runtime: string;
  agent: string;
  account: string;
}

/**
 * Modal that signs the owner in to a kept-login agent (Grok Build, Codex, Muse Code) before
 * sending a task, backed by a disposable host sandbox running the unmodified official CLI.
 */
export function PreTaskSignInDialog({
  target,
  onClose,
  onSignedIn,
}: {
  target: PreTaskSignInTarget | null;
  onClose: () => void;
  onSignedIn?: (runtime: string) => void;
}) {
  const t = useT();
  const [status, setStatus] = useState<GuidedSignInStatus>('starting');
  const [rawOutput, setRawOutput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const sessionIdRef = useRef<string | null>(null);
  /** The CLI is done, and the server removes its sandbox once the sign-in is stored. */
  const completedRef = useRef(false);
  const onSignedInRef = useRef(onSignedIn);
  onSignedInRef.current = onSignedIn;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const tRef = useRef(t);
  tRef.current = t;

  const runtime = target?.runtime ?? '';
  const agent = target?.agent ?? '';
  const account = target?.account ?? '';

  const cancelActive = useCallback((activeRuntime: string) => {
    const activeId = sessionIdRef.current;
    sessionIdRef.current = null;
    if (activeId && !completedRef.current) {
      void cancelPreTaskSignIn(activeRuntime, activeId).catch(() => {});
    }
  }, []);

  useEffect(() => {
    if (!runtime) return;
    const controller = new AbortController();
    completedRef.current = false;
    sessionIdRef.current = null;
    setStatus('starting');
    setRawOutput('');
    setError(null);

    let closeTimer: ReturnType<typeof setTimeout> | undefined;
    let kept = false;

    void (async () => {
      try {
        const session = await startPreTaskSignIn(runtime);
        if (controller.signal.aborted) {
          void cancelPreTaskSignIn(runtime, session.id).catch(() => {});
          return;
        }
        sessionIdRef.current = session.id;
        setStatus('waiting');

        let exitCode: number | null = null;
        await streamPreTaskSignIn(runtime, session.id, {
          signal: controller.signal,
          onOutput: (chunk) => setRawOutput((prev) => prev + chunk),
          onExit: (code) => {
            exitCode = code;
          },
        });
        if (controller.signal.aborted) return;

        if (exitCode !== 0) {
          cancelActive(runtime);
          setStatus('failed');
          setError(tRef.current('subscription.guidedExitedError', { agent }));
          return;
        }

        setStatus('completing');
        completedRef.current = true;
        const result = await completePreTaskSignIn(runtime, session.id);
        if (controller.signal.aborted) return;
        sessionIdRef.current = null;

        if (!result.kept) {
          setStatus('failed');
          setError(tRef.current('subscription.guidedSaveFailed', { account }));
          return;
        }

        setStatus('done');
        kept = true;
        notifyKeptSignInsChanged();
        onSignedInRef.current?.(runtime);
        closeTimer = setTimeout(() => onCloseRef.current(), 900);
      } catch (cause: unknown) {
        if (controller.signal.aborted) return;
        completedRef.current = false;
        cancelActive(runtime);
        setStatus('failed');
        setError(say(tRef.current, failure(cause, 'subscription.guidedStartFailed')));
      }
    })();

    // A page that goes away unmounts nothing, and one kept for Back returns to this sign-in.
    const onPageHide = (event: PageTransitionEvent) => {
      if (!event.persisted && !completedRef.current) cancelActive(runtime);
    };
    window.addEventListener('pagehide', onPageHide);

    return () => {
      window.removeEventListener('pagehide', onPageHide);
      if (closeTimer) clearTimeout(closeTimer);
      controller.abort();
      cancelActive(runtime);
      // Once the dialog has gone, by itself or not: Nimbo may be right behind it.
      if (kept) tellNimbo({ kind: 'plan', runtime, account });
    };
  }, [runtime, agent, account, attempt, cancelActive]);

  if (!target) return null;

  const handleClose = () => {
    cancelActive(target.runtime);
    onClose();
  };

  return (
    <DialogFrame
      title={t('subscription.signIn', { account: target.account })}
      description={t('subscription.guidedDialogSubtitle', {
        agent: target.agent,
        account: target.account,
      })}
      closeLabel={t('subscription.guidedClose')}
      size="md"
      busy={status === 'completing'}
      onClose={handleClose}
      footer={
        status !== 'done' ? (
          <Button size="sm" onClick={handleClose} disabled={status === 'completing'}>
            {t('subscription.guidedCancel')}
          </Button>
        ) : undefined
      }
    >
      <GuidedSignInCard
        runtime={target.runtime}
        agent={target.agent}
        account={target.account}
        kept
        status={status}
        rawOutput={rawOutput}
        error={error}
        onSubmitCode={async (code) => {
          const activeId = sessionIdRef.current;
          if (!activeId) return;
          await sendPreTaskSignInInput(target.runtime, activeId, `${code}\r`);
        }}
        onRetry={() => setAttempt((count) => count + 1)}
      />
    </DialogFrame>
  );
}
