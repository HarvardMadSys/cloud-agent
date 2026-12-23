'use client';

import { useId, type ReactNode } from 'react';

/** The type of a section's heading, for a heading that stands without a `Section`. */
export const SECTION_HEADING = 'text-sm font-semibold leading-6 text-foreground';

/**
 * One section of a page or a panel: its heading with its actions at the far end, a line on what it
 * is for, then its content. The heading names the region.
 *
 * Admin draws on the page itself, so a hairline under the heading sets the content apart. `ruled`
 * turns it off where the content has lines of its own, as a settings page's bordered groups do.
 */
export function Section({
  id,
  frameId,
  title,
  label,
  level = 2,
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
  /** The region's name, when it is not its heading. */
  label?: string;
  /** 3 inside a panel, whose title is the `h2`. */
  level?: 2 | 3;
  description?: ReactNode;
  actions?: ReactNode;
  ruled?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const ownId = useId();
  const headingId = id ?? ownId;
  const Heading = `h${level}` as const;
  const headed = Boolean(title || actions);
  const head = (
    <>
      {headed ? (
        <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-1">
          <div className="min-w-0 flex-[1_1_12rem]">
            {title ? (
              <Heading id={headingId} className={SECTION_HEADING}>
                {title}
              </Heading>
            ) : null}
          </div>
          {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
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
