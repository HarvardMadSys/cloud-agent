'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers/LocaleProvider';

import { buttonClass } from './Button';
import { ErrorText } from './ErrorText';

const LAYOUT = {
  row: 'flex flex-wrap items-center gap-x-3 gap-y-2',
  center: 'flex flex-col items-center gap-3 text-center',
  inline: 'break-words',
};

const TONE = {
  error: 'text-status-error',
  warning: 'text-status-warning',
  quiet: 'text-secondary',
};

const BUTTON = `${buttonClass('secondary')} shrink-0`;
/**
 * In the ink of the message. A finger gets 44px of height over the word, and more width only to its
 * right: the message before it can end in a button of its own.
 */
const WORD =
  "ui-focus-ring rounded underline underline-offset-2 [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:left-0 [@media(pointer:coarse)]:after:-right-2 [@media(pointer:coarse)]:after:top-1/2 [@media(pointer:coarse)]:after:h-11 [@media(pointer:coarse)]:after:-translate-y-1/2 [@media(pointer:coarse)]:after:content-['']";
/** Room for those 44px inside the notice, from a 16px line up, so they never cover the next row. */
const WORD_ROOM = '[@media(pointer:coarse)]:py-3.5';

/**
 * What failed, and the button that does it again. The whole is one alert, or a status where nothing
 * the reader asked for has failed. `className` gives the text size and the place on the page.
 */
export function RetryNotice({
  message,
  detail,
  onRetry,
  label,
  name,
  busy = false,
  layout = 'row',
  tone = 'error',
  className = '',
}: {
  message: ReactNode;
  /** The reason, under the message. Not for `inline`. */
  detail?: ReactNode;
  /** Without it there is no button: there is nothing to do again. */
  onRetry?: () => void;
  /** The button's name, for a page in one language only or an action that is not a plain retry. */
  label?: string;
  /** What a screen reader calls the button, where the page has several. */
  name?: string;
  /** The button stops acting but keeps the focus. */
  busy?: boolean;
  /**
   * `center` stands in a list's place, `row` on a line of its own, and `inline` in a narrow place,
   * where the button is a word at the end of the message.
   */
  layout?: keyof typeof LAYOUT;
  /** `warning` over what is from an earlier read, `quiet` where the page works without it. */
  tone?: keyof typeof TONE;
  className?: string;
}) {
  const t = useT();
  const inline = layout === 'inline';
  const Words = inline ? 'span' : 'div';
  return (
    <div
      role={tone === 'error' ? 'alert' : 'status'}
      className={`${LAYOUT[layout]} ${inline && onRetry ? WORD_ROOM : ''} ${TONE[tone]} ${className}`}
    >
      <Words className={inline ? undefined : 'min-w-0 break-words'}>
        {tone === 'error' ? <ErrorText as="span">{message}</ErrorText> : message}
        {detail ? <p className="mt-1 text-xs leading-5 text-secondary">{detail}</p> : null}
      </Words>
      {onRetry ? (
        <>
          {inline ? ' ' : null}
          <button
            type="button"
            aria-label={name}
            aria-disabled={busy}
            onClick={() => {
              if (!busy) onRetry();
            }}
            className={`ui-button-held ${inline ? WORD : BUTTON}`}
          >
            {label ?? t('common.retry')}
          </button>
        </>
      ) : null}
    </div>
  );
}
