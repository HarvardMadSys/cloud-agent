'use client';

import { useId, type ReactNode, type Ref } from 'react';
import { About } from './About';

/** The type of a section's heading, for a heading that stands without a `Section`. */
export const SECTION_HEADING = 'text-sm font-semibold leading-6 text-foreground';

function SectionTitle({
  id,
  titleRef,
  level,
  about,
  children,
}: {
  id: string;
  titleRef?: Ref<HTMLHeadingElement>;
  level: 2 | 3;
  about?: ReactNode;
  children: ReactNode;
}) {
  const Heading = `h${level}` as const;
  return (
    <div className="flex items-center gap-1">
      <Heading
        ref={titleRef}
        id={id}
        tabIndex={titleRef ? -1 : undefined}
        className={`min-w-0 ${SECTION_HEADING} ${titleRef ? 'ui-focus-ring scroll-mt-4 rounded' : ''}`}
      >
        {children}
      </Heading>
      {about ? <About name={children}>{about}</About> : null}
    </div>
  );
}

/**
 * One section of a page or a panel: its heading with its actions at the far end, then its content.
 * The heading names the region and says what it is for. How its figures are measured, or what they
 * leave out, goes in `about`, behind an (i); `description` is for a line that has to be read.
 *
 * Admin draws on the page itself, so a hairline under the heading sets the content apart. `ruled`
 * turns it off where the content has lines of its own, as a settings page's bordered groups do.
 */
export function Section({
  id,
  frameId,
  title,
  titleRef,
  label,
  level = 2,
  about,
  description,
  actions,
  ruled = true,
  className,
  children,
}: {
  /** The heading's id, for a link that lands on this section. */
  id?: string;
  /** The region's own id, where links land on that instead. */
  frameId?: string;
  /** Without one the content brings its own heading. */
  title?: ReactNode;
  /** For a page that gives the heading focus, as when something above fills this section. */
  titleRef?: Ref<HTMLHeadingElement>;
  /** The region's name, when it is not its heading. */
  label?: string;
  /** 3 inside a panel, whose title is the `h2`. */
  level?: 2 | 3;
  /** What the (i) beside the heading opens. */
  about?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  ruled?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const ownId = useId();
  const headingId = id ?? ownId;
  const headed = Boolean(title || actions);
  const head = (
    <>
      {headed ? (
        // Actions that wrap under the heading stay off its (i) and what follows, for a finger.
        <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-1 [@media(pointer:coarse)]:gap-y-2.5">
          <div className="min-w-0 flex-[1_1_12rem]">
            {title ? (
              <SectionTitle id={headingId} titleRef={titleRef} level={level} about={about}>
                {title}
              </SectionTitle>
            ) : null}
          </div>
          {actions ? (
            <div className="flex min-w-0 flex-wrap items-center gap-2 [@media(pointer:coarse)]:min-h-8">
              {actions}
            </div>
          ) : null}
        </div>
      ) : null}
      {description ? (
        <p className="max-w-2xl text-pretty text-[13px] leading-5 text-secondary">{description}</p>
      ) : null}
    </>
  );
  return (
    <section
      id={frameId}
      aria-label={label}
      aria-labelledby={title && !label ? headingId : undefined}
      className={`min-w-0 ${className ?? ''}`}
    >
      {ruled ? (
        <>
          {headed || description ? <div className="border-b border-border pb-2">{head}</div> : null}
          <div className={headed || description ? 'pt-2' : undefined}>{children}</div>
        </>
      ) : (
        <>
          {head}
          {children}
        </>
      )}
    </section>
  );
}
