'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { pageLanguage } from './anchoredPopover';
import { InfoPopover } from './InfoPopover';

/**
 * The (i) beside a page's title, a section's heading or a field's label. It opens what most readers
 * do not need there: how a figure is measured, what a setting costs or what it does not cover. It
 * goes after the heading or label, outside it, so that it is no part of its name.
 */
export function About({
  name,
  actions,
  className = '',
  children,
}: {
  name: ReactNode;
  /** Buttons under the notes (`InfoPopover`). */
  actions?: (close: () => void) => ReactNode;
  className?: string;
  children: ReactNode;
}) {
  const { locale, t } = useLocale();
  const mark = useRef<HTMLSpanElement>(null);
  // Its name is in the reader's language, what it opens in the page's: Admin is in English.
  const [lang, setLang] = useState<string>();
  useLayoutEffect(() => setLang(pageLanguage(mark.current?.parentElement ?? null)), []);
  return (
    // The button is larger than a line of text, which keeps its height, and larger still on touch.
    <span
      ref={mark}
      lang={LOCALE_HTML_LANG[locale]}
      className={`inline-flex h-5 shrink-0 items-center align-middle ${className || '[@media(pointer:coarse)]:-ml-2'}`}
    >
      <InfoPopover
        label={typeof name === 'string' ? t('common.about', { name }) : t('common.moreInformation')}
        actions={
          actions &&
          ((close) => (
            <div lang={lang} className="contents">
              {actions(close)}
            </div>
          ))
        }
      >
        <div lang={lang} className="space-y-2">
          {children}
        </div>
      </InfoPopover>
    </span>
  );
}
