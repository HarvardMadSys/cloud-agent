'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { InfoPopover } from '@/components/ui/InfoPopover';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

export const ADMIN_PAGE = 'mx-auto w-full max-w-[1440px] px-4 py-4 sm:px-5 lg:px-6';

/**
 * An admin page's name, and what it is for on one line. The admin sections
 * sit under this header on every page, so it keeps one height whatever a page
 * says: a description longer than its line is cut, and an (i) beside it opens
 * all of it. `details` is what a page says about itself beyond that line; the
 * (i) opens it too.
 */
export function AdminPageHeader({
  section,
  description,
  details,
}: {
  section: string;
  description: string;
  details?: ReactNode;
}) {
  const { line, cut, lang } = useCut(description);
  return (
    <header>
      <h1 lang="en" className="text-[12px] font-semibold uppercase tracking-[0.12em] text-accent">
        Admin
      </h1>
      <p className="mt-0.5 truncate text-xl font-semibold tracking-[-0.015em] text-foreground">
        {section}
      </p>
      {/* One line high, the (i) too: on a touch screen its larger target
          overhangs the line rather than making it taller. */}
      <div className="mt-1 flex h-5 max-w-3xl items-center gap-1 text-[13px] leading-5 text-muted">
        <span ref={line} className="min-w-0 truncate">
          {description}
        </span>
        {(cut || details) && (
          <About section={section} lang={lang}>
            {cut && <p>{description}</p>}
            {details && <div>{details}</div>}
          </About>
        )}
      </div>
    </header>
  );
}

/**
 * Whether the text in `line` is cut, measured again as the line's width
 * changes, and the language it is marked in, for the same text elsewhere.
 */
function useCut(text: string) {
  const line = useRef<HTMLSpanElement>(null);
  const [cut, setCut] = useState(false);
  const [lang, setLang] = useState<string | undefined>();
  useLayoutEffect(() => {
    const element = line.current;
    if (!element) return undefined;
    setLang(element.closest('[lang]')?.getAttribute('lang') ?? undefined);
    const measure = () => setCut(element.scrollWidth > element.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);
  return { line, cut, lang };
}

/**
 * The (i) and what it opens. Its name is in the administrator's language, as
 * the console's tabs are; what it opens is in the language of the page.
 */
function About({
  section,
  lang,
  children,
}: {
  section: string;
  lang: string | undefined;
  children: ReactNode;
}) {
  const { locale, t } = useLocale();
  return (
    <span lang={LOCALE_HTML_LANG[locale]} className="inline-flex h-5 shrink-0 items-center">
      <InfoPopover label={t('admin.aboutPage', { section })}>
        <div lang={lang} className="space-y-2">
          {children}
        </div>
      </InfoPopover>
    </span>
  );
}
