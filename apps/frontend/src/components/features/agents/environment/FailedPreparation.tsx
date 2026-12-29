import { useLayoutEffect, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Callout } from '@/components/ui/Callout';
import { ErrorText } from '@/components/ui/ErrorText';
import { usePhaseLabel } from './EnvironmentStatus';

/** The step of the preparation that failed, and what can be done about it. */
export function FailedPreparation({
  phase,
  busy,
  skipArmed,
  onRetry,
  onSkip,
  returnFocus,
}: {
  phase: string;
  /** A Retry or Skip is out, also one sent before this was last shown. */
  busy: boolean;
  /** The next turn already leaves out the start script. */
  skipArmed: boolean;
  onRetry: () => void;
  onSkip: () => void;
  /** Gets the focus of a button that goes with this. */
  returnFocus: RefObject<HTMLElement | null>;
}) {
  const t = useT();
  const label = usePhaseLabel();
  const actions = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const row = actions.current;
    const next = returnFocus.current;
    return () => {
      if (row?.contains(document.activeElement)) next?.focus();
    };
  }, [returnFocus]);
  const starting = phase === 'start';
  return (
    <Callout tone="error" className="space-y-2">
      <ErrorText className="text-sm font-medium">
        {t('environment.failedStep', { phase: label(phase) })}
      </ErrorText>
      <div ref={actions} className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="ui-button ui-button-secondary ui-button-held"
          aria-disabled={busy}
          onClick={onRetry}
        >
          {t('environment.retryPreparation')}
        </button>
        {starting ? (
          <span className="inline-flex items-center gap-1">
            <button
              type="button"
              className="ui-button ui-button-ghost ui-button-held"
              aria-disabled={busy || skipArmed}
              onClick={() => skipArmed || onSkip()}
            >
              {t('environment.skipStart')}
            </button>
            <About name={t('environment.skipStart')}>{t('environment.skipHint')}</About>
          </span>
        ) : null}
      </div>
      {skipArmed && starting ? (
        <p className="text-xs text-secondary">{t('environment.skipArmed')}</p>
      ) : null}
    </Callout>
  );
}

/** Why a Retry or Skip failed; the preparation may be over by then. */
export function PreparationError({ children }: { children: string | null }) {
  return children ? (
    <ErrorText role="alert" className="text-xs">
      {children}
    </ErrorText>
  ) : null;
}
