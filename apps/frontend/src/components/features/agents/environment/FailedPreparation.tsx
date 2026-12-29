import { useLayoutEffect, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Callout } from '@/components/ui/Callout';
import { ErrorText } from '@/components/ui/ErrorText';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { usePhaseLabel } from './EnvironmentStatus';

/**
 * The step of the preparation that failed, and what can be done about it. It goes once a read shows
 * the steps running or done, and takes the error of a Retry that lost its connection with it.
 */
export function FailedPreparation({
  phase,
  skipArmed,
  retry,
  skip,
  returnFocus,
}: {
  phase: string;
  /** The next turn already leaves out the start script. */
  skipArmed: boolean;
  retry: () => Promise<void>;
  skip: () => Promise<void>;
  /** Gets the focus of a button that goes with this. */
  returnFocus: RefObject<HTMLElement | null>;
}) {
  const t = useT();
  const label = usePhaseLabel();
  const { busy, error, run } = useAction((cause) => say(t, failure(cause, 'common.failed')));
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
          aria-disabled={Boolean(busy)}
          onClick={() => void run(retry)}
        >
          {t('environment.retryPreparation')}
        </button>
        {starting ? (
          <span className="inline-flex items-center gap-1">
            <button
              type="button"
              className="ui-button ui-button-ghost ui-button-held"
              aria-disabled={Boolean(busy) || skipArmed}
              onClick={() => skipArmed || void run(skip)}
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
      {error ? (
        <ErrorText role="alert" className="text-xs">
          {error}
        </ErrorText>
      ) : null}
    </Callout>
  );
}
