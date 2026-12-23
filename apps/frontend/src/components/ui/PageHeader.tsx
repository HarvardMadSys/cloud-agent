'use client';

import type { ReactNode, Ref } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { useCut } from '@/lib/useCut';
import { InfoPopover } from './InfoPopover';

const DESCRIPTION = 'mt-2 text-[15px] leading-[1.375rem] text-secondary';

/** Actions that are one icon stay beside the title. Others go under it on a phone. */
const ONE_ICON = {
  row: 'flex-wrap has-[>div>button:only-child>svg:only-child]:flex-nowrap',
  actions:
    'max-[480px]:w-full has-[>button:only-child>svg:only-child]:w-auto has-[>button:only-child>svg:only-child]:shrink-0',
};

/**
 * The top of a page: the way back, then the `h1` with what the page is for, and the page's actions
 * at the far end, or under them where there is no room.
 *
 * With `oneLine`, as on Admin's index pages, the header keeps one height whatever its page says: a
 * description longer than its line is cut, and an (i) beside it opens all of it, with `details`.
 */
export function PageHeader({
  oneLine = false,
  title,
  titleId,
  titleRef,
  mark,
  description,
  details,
  back,
  actions,
  children,
}: {
  /** Keep the description to one line. */
  oneLine?: boolean;
  title: string;
  titleId?: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  titleRef?: Ref<HTMLHeadingElement>;
  /** A word beside the title that says what the thing is, such as Admin. */
  mark?: ReactNode;
  /** With `oneLine`, its line is kept while the text is empty. */
  description?: string;
  /** What a page says beyond its one line, behind the (i). */
  details?: ReactNode;
  /** A `BackLink`. */
  back?: ReactNode;
  actions?: ReactNode;
  /** Lines between the title and the description, such as a state and an ID. */
  children?: ReactNode;
}) {
  return (
    <header className="flex min-w-0 flex-col gap-2">
      {back}
      <div className={`flex items-start justify-between gap-x-6 gap-y-3 ${ONE_ICON.row}`}>
        <div className="min-w-0 flex-[1_1_20rem]">
          <h1
            ref={titleRef}
            id={titleId}
            tabIndex={titleRef ? -1 : undefined}
            className="break-words text-[1.75rem] font-semibold leading-tight tracking-[-0.024em] text-foreground focus:outline-none"
          >
            {title}
            {mark ? (
              <>
                {' '}
                <span className="ml-1.5 inline-block text-xs font-normal tracking-normal text-secondary">
                  {mark}
                </span>
              </>
            ) : null}
          </h1>
          {children}
          {description === undefined ? null : oneLine ? (
            <OneLine title={title} text={description} details={details} />
          ) : (
            <p className={`max-w-xl text-pretty ${DESCRIPTION}`}>{description}</p>
          )}
        </div>
        {actions ? (
          <div className={`flex flex-wrap items-center gap-2 ${ONE_ICON.actions}`}>{actions}</div>
        ) : null}
      </div>
    </header>
  );
}

function OneLine({ title, text, details }: { title: string; text: string; details?: ReactNode }) {
  const { line, cut, lang } = useCut(text);
  return (
    // On a touch screen the (i)'s larger target overhangs the line.
    <div className={`flex h-[1.375rem] max-w-3xl items-center gap-1 ${DESCRIPTION}`}>
      <span ref={line} className="min-w-0 truncate">
        {text}
      </span>
      {(cut || details) && (
        <About title={title} lang={lang}>
          {cut && <p>{text}</p>}
          {details && <div>{details}</div>}
        </About>
      )}
    </div>
  );
}

/** The (i)'s name is in the administrator's language; what it opens is in the page's. */
function About({
  title,
  lang,
  children,
}: {
  title: string;
  lang: string | undefined;
  children: ReactNode;
}) {
  const { locale, t } = useLocale();
  return (
    <span lang={LOCALE_HTML_LANG[locale]} className="inline-flex h-5 shrink-0 items-center">
      <InfoPopover label={t('admin.aboutPage', { section: title })}>
        <div lang={lang} className="space-y-2">
          {children}
        </div>
      </InfoPopover>
    </span>
  );
}
