'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers/LocaleProvider';

import { ErrorText } from './ErrorText';

const LAYOUT = {
  row: 'flex flex-wrap items-center gap-x-3 gap-y-2',
  center: 'flex flex-col items-center gap-3 text-center',
};

/**
 * What failed, and the button that does it again. The whole is one alert. `className` gives the
 * text size and the place on the page.
 */
export function RetryNotice({
  message,
  detail,
  onRetry,
  label,
  busy = false,
  layout = 'row',
  className = '',
}: {
  message: ReactNode;
  /** The reason, under the message. */
  detail?: ReactNode;
  /** Without it there is no button: there is nothing to do again. */
  onRetry?: () => void;
  /** The button's name, for a page in one language only or an action that is not a plain retry. */
  label?: string;
  /** The button stops acting but keeps the focus. */
  busy?: boolean;
  /** `center` stands in a list's place, `row` on a line of its own. */
  layout?: keyof typeof LAYOUT;
  className?: string;
}) {
  const t = useT();
  return (
    <div role="alert" className={`${LAYOUT[layout]} ${className}`}>
      <div className="min-w-0 break-words">
        <ErrorText as="span">{message}</ErrorText>
        {detail ? <p className="mt-1 text-xs leading-5 text-secondary">{detail}</p> : null}
      </div>
      {onRetry ? (
        <button
          type="button"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onRetry();
          }}
          className="ui-button ui-button-secondary ui-button-held shrink-0"
        >
          {label ?? t('common.retry')}
        </button>
      ) : null}
    </div>
  );
}
