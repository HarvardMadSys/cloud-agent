'use client';

import type { ReactNode, Ref } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { useCut } from '@/lib/useCut';
import { InfoPopover } from './InfoPopover';

interface Size {
  title: string;
  description: string;
  /** Set where the description keeps to one line: the height of that line. */
  line?: string;
}

const LARGE: Size = {
  title: 'text-[1.75rem] leading-tight tracking-[-0.024em]',
  description: 'mt-2 max-w-xl text-[15px] leading-[1.375rem]',
};
const SMALL: Size = {
  title: 'text-[1.375rem] leading-7 tracking-[-0.02em]',
  description: 'mt-1 text-[13px] leading-5',
  line: 'h-5',
};

/** The size of each area's headers. This is the only place that says it. */
const SIZES = {
  settings: LARGE,
  admin: SMALL,
  /** An admin detail page: its description wraps. */
  detail: { title: SMALL.title, description: 'mt-1 max-w-3xl text-sm leading-5' },
  account: { title: 'text-2xl', description: 'mt-4 text-sm' },
  waitlist: { title: 'text-2xl', description: 'mt-2 text-sm leading-6' },
  invitation: { title: 'text-2xl tracking-tight', description: 'mt-2 text-sm leading-6' },
  setup: { title: 'text-lg', description: 'mt-3 text-sm' },
} satisfies Record<string, Size>;

/**
 * The top of a page: the way back, then the `h1` with what the page is for, and the page's actions
 * at the far end, or under them where there is no room.
 *
 * An `admin` header keeps one height whatever its page says: a description longer than its line is
 * cut, and an (i) beside it opens all of it, with `details`.
 */
export function PageHeader({
  size = 'settings',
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
  size?: keyof typeof SIZES;
  title: string;
  titleId?: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  titleRef?: Ref<HTMLHeadingElement>;
  /** A word beside the title that says what the thing is, such as Admin. */
  mark?: ReactNode;
  /** Admin keeps its line while the text is empty. */
  description?: string;
  /** What an admin page says beyond its description, behind the (i). */
  details?: ReactNode;
  /** A `BackLink`. */
  back?: ReactNode;
  actions?: ReactNode;
  /** Lines between the title and the description, such as a state and an ID. */
  children?: ReactNode;
}) {
  const look: Size = SIZES[size];
  return (
    <header className="flex min-w-0 flex-col gap-2">
      {back}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-[1_1_20rem]">
          <h1
            ref={titleRef}
            id={titleId}
            tabIndex={titleRef ? -1 : undefined}
            className={`break-words font-semibold text-foreground focus:outline-none ${look.title}`}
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
          {description === undefined ? null : look.line ? (
            <OneLine title={title} text={description} details={details} look={look} />
          ) : (
            <p className={`text-pretty text-secondary ${look.description}`}>{description}</p>
          )}
        </div>
        {actions ? (
          <div className="flex flex-wrap items-center gap-2 max-[480px]:w-full">{actions}</div>
        ) : null}
      </div>
    </header>
  );
}

function OneLine({
  title,
  text,
  details,
  look,
}: {
  title: string;
  text: string;
  details?: ReactNode;
  look: Size;
}) {
  const { line, cut, lang } = useCut(text);
  return (
    // On a touch screen the (i)'s larger target overhangs the line.
    <div
      className={`flex max-w-3xl items-center gap-1 text-secondary ${look.description} ${look.line}`}
    >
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
