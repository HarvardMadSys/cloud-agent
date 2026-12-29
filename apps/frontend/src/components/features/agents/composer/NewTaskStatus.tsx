'use client';

import { useId } from 'react';
import { useTouchScreen } from '@/lib/touchScreen';
import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';

/** Names the hint of the key that runs. None on a touch screen, where it only breaks the line. */
export function useKeyboardHintId(): string | undefined {
  const id = useId();
  return useTouchScreen() ? undefined : id;
}

/**
 * Under New task's box: why the plugins chosen stop Run, that a trip to connect GitHub is leaving,
 * and the keyboard hint the box is described by.
 */
export function NewTaskStatus({
  pluginsBlocked,
  pluginBlockedReason,
  onManagePlugins,
  leaving,
  keyboardHintId,
}: {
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
