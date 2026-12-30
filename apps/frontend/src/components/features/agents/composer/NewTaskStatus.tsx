'use client';

import { useId } from 'react';
import { useTouchScreen } from '@/lib/touchScreen';
import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';

/** Names the hint of the key that runs. None on a touch screen, where it only breaks the line. */
export function useKeyboardHintId(): string | undefined {
  const id = useId();
  return useTouchScreen() ? undefined : id;
}

/**
 * Under New task's box: that Run waits for a model, with the way to the list, why the plugins
 * chosen stop it, that a trip to connect GitHub is leaving, and the keyboard hint the box is
 * described by.
 */
export function NewTaskStatus({
  modelToChoose,
  onChooseModel,
  pluginsBlocked,
  pluginBlockedReason,
  onManagePlugins,
  leaving,
  keyboardHintId,
}: {
  /** There are models, and none is chosen. The app never picks one: it decides what a task costs. */
  modelToChoose: boolean;
  onChooseModel: () => void;
  /** The plugins chosen stop Run, for `pluginBlockedReason`. */
  pluginsBlocked: boolean;
  pluginBlockedReason?: string;
  onManagePlugins: () => void;
  leaving: boolean;
  keyboardHintId?: string;
}) {
  const t = useT();
  return (
    <>
      {modelToChoose ? (
        <RetryNotice
          layout="inline"
          tone="quiet"
          className="mt-3 text-center text-[13px]"
          message={t('composer.noModelChosen')}
          label={t('composer.chooseModelPlaceholder')}
          onRetry={onChooseModel}
        />
      ) : null}

      {pluginsBlocked ? (
        <ErrorText role="alert" className="mt-3 text-center text-sm">
          {pluginBlockedReason}{' '}
          <button type="button" className="underline" onClick={onManagePlugins}>
            {t('plugins.manage')}
          </button>
        </ErrorText>
      ) : null}

      {leaving ? (
        <p role="status" className="mt-3 text-center text-xs leading-5 text-secondary">
          {t('connect.leaving')}
        </p>
      ) : null}

      {/* Not drawn: Run's mark and title say the key. It still describes the box. */}
      {keyboardHintId ? (
        <p id={keyboardHintId} hidden>
          {t('composer.keyboardHint')}
        </p>
      ) : null}
    </>
  );
}
