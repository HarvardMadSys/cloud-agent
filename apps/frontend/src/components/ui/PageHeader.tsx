'use client';

import type { ReactNode, Ref } from 'react';
import { About } from './About';

/** Actions that are one `IconButton` stay beside the title. Others go under it on a phone. */
const ONE_ICON = {
  row: 'flex-wrap has-[>div>.ui-icon-button:only-child]:flex-nowrap',
  actions:
    'max-[480px]:w-full has-[>.ui-icon-button:only-child]:w-auto has-[>.ui-icon-button:only-child]:shrink-0',
};

/**
 * The top of a page: the way back, then the `h1`, and the page's actions at the far end, or under
 * it where there is no room. The title says what the page is for. What a reader may still want to
 * know goes in `about`, behind an (i); `description` is for a page that has to be told, such as one
 * that could not be opened.
 */
export function PageHeader({
  title,
  titleId,
  titleRef,
  mark,
  description,
  about,
  back,
  actions,
  beside = false,
  children,
}: {
  title: string;
  titleId?: string;
  /** For a page that gives its heading focus, as once a failed read is retried. */
  titleRef?: Ref<HTMLHeadingElement>;
  /** A word beside the title that says what the thing is, such as Admin. */
  mark?: ReactNode;
  description?: string;
  /** What the page's figures cover or leave out, behind an (i) beside the title. */
  about?: ReactNode;
  /** A `BackLink`. */
  back?: ReactNode;
  actions?: ReactNode;
  /** The actions are short, such as a time and one icon, and stay beside the title on a phone. */
  beside?: boolean;
  /** Lines between the title and the description, such as a state and an ID. */
  children?: ReactNode;
}) {
  return (
    <header className="flex min-w-0 flex-col gap-2">
      {back}
      <div
        className={`flex items-start justify-between gap-x-6 gap-y-3 ${beside ? '' : ONE_ICON.row}`}
      >
        <div className="min-w-0 flex-[1_1_20rem]">
          <div className="flex items-center gap-1">
            <h1
              ref={titleRef}
              id={titleId}
              tabIndex={titleRef ? -1 : undefined}
              className="min-w-0 break-words text-[1.75rem] font-semibold leading-tight tracking-[-0.024em] text-foreground focus:outline-none"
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
            {about ? <About name={title}>{about}</About> : null}
          </div>
          {children}
          {description ? (
            <p className="mt-2 max-w-xl text-pretty text-[15px] leading-[1.375rem] text-secondary">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div
            className={`flex items-center gap-2 ${beside ? 'shrink-0' : `flex-wrap ${ONE_ICON.actions}`}`}
          >
            {actions}
          </div>
        ) : null}
      </div>
    </header>
  );
}
