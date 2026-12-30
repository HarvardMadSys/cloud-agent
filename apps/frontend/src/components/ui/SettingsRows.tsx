'use client';

import { About } from '@/components/ui/About';
import { Badge } from '@/components/ui/Badge';
import { Disclosing } from '@/components/ui/Disclosing';
import { MovingRows } from '@/components/ui/MovingRows';
import { Section } from '@/components/ui/Section';

/**
 * The parts every settings page is laid out with: sections of a label and one group of rows. The
 * group is the only bordered surface; nothing bordered goes inside it.
 */

/** The shared `Section`, with the room every settings page leaves above one. */
export function SettingsSection({
  id,
  formerId,
  title,
  about,
  description,
  action,
  children,
  className = '',
}: {
  /** The heading's id, for a link that lands on this section. */
  id?: string;
  /** The id it had before, which links saved then name. They land on the section. */
  formerId?: string;
  title?: React.ReactNode;
  /** What the (i) beside the label opens. */
  about?: React.ReactNode;
  description?: React.ReactNode;
  /** One quiet control beside the label. */
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <Section
      id={id}
      frameId={formerId}
      title={title}
      about={about}
      description={description}
      actions={action}
      ruled={false}
      className={`mt-10 phone:mt-6 ${className}`}
    >
      {children}
    </Section>
  );
}

const GROUP =
  'ui-rows mt-3 phone:mt-2 divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface';

export function SettingsGroup({
  as: Tag = 'div',
  rows,
  children,
  ...rest
}: {
  as?: 'div' | 'ul' | 'ol' | 'dl';
  /** For rows that come and go: which there are, null until they are read (`MovingRows`). */
  rows?: readonly (string | number)[] | null;
  children: React.ReactNode;
} & Omit<React.HTMLAttributes<HTMLElement>, 'className' | 'children'>) {
  if (rows === undefined) {
    return (
      <Tag {...rest} className={GROUP}>
        {children}
      </Tag>
    );
  }
  return (
    <MovingRows as={Tag} rows={rows} {...rest} className={GROUP}>
      {children}
    </MovingRows>
  );
}

/**
 * On a phone the controls wrap under the title. The last of them ends that line, and a field takes
 * what the others leave of it.
 */
const LINE_OF_ITS_OWN =
  'flex-wrap phone:grow phone:[&>:last-child:not(:first-child)]:ml-auto phone:[&>input]:min-w-40 phone:[&>input]:flex-1';

/**
 * One row of a group. `details` is drawn under the row, inside it, for what opens in place; the
 * rows after it slide as it comes and goes.
 */
export function SettingsRow({
  as = 'div',
  title,
  titleId,
  about,
  description,
  descriptionId,
  mono = false,
  plain = false,
  fill = false,
  className = '',
  badge,
  children,
  details,
  disclosed = false,
}: {
  as?: 'div' | 'li';
  title?: React.ReactNode;
  titleId?: string;
  /** What the (i) beside the title opens. */
  about?: React.ReactNode;
  description?: React.ReactNode;
  descriptionId?: string;
  /** The title is an identifier: a model ID, a host name. */
  mono?: boolean;
  /** The title is content, such as a saved memory, not a setting's name. */
  plain?: boolean;
  /**
   * The right side takes the whole line where it wraps under the title: a field in it can `grow`,
   * and a chevron can sit at the end (`ml-auto`).
   */
  fill?: boolean;
  className?: string;
  badge?: React.ReactNode;
  children?: React.ReactNode;
  details?: React.ReactNode;
  /** The row itself is what a control above it opens, inside a `Disclosing`. */
  disclosed?: boolean;
}) {
  const titleClass = mono
    ? 'font-mono text-[13px] leading-5 phone:text-[14px]'
    : `text-sm leading-5 phone:text-[16px] phone:leading-[22px] ${plain ? '' : 'font-medium phone:font-normal'}`;
  return (
    <Disclosing
      as={as}
      open={Boolean(details)}
      data-disclosure-body={disclosed ? '' : undefined}
      className={`bg-surface ${className}`}
    >
      <div className="flex min-h-[3.25rem] flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5">
        {/* Beside a `fill` side, whose share is 1, the title still takes the free width. */}
        <div className="min-w-0 flex-[999_1_14rem]">
          {title ? (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 phone:flex-nowrap">
              <span id={titleId} className={`min-w-0 break-words text-foreground ${titleClass}`}>
                {title}
              </span>
              {about ? (
                // As close to the title as in a section's heading.
                <span className="-ml-1 inline-flex">
                  <About name={title}>{about}</About>
                </span>
              ) : null}
              {badge ? <Badge>{badge}</Badge> : null}
            </div>
          ) : null}
          {description ? (
            <div
              id={descriptionId}
              className={`max-w-lg text-pretty break-words text-[13px] leading-5 text-secondary phone:text-[14px] ${title ? 'mt-0.5' : ''}`}
            >
              {description}
            </div>
          ) : null}
        </div>
        {children ? (
          <div
            className={`flex min-w-0 items-center gap-x-2.5 gap-y-1.5 text-[13px] leading-5 phone:text-[14px] ${fill ? 'grow' : LINE_OF_ITS_OWN}`}
          >
            {children}
          </div>
        ) : null}
      </div>
      {details ? (
        <div data-disclosure-body="" className="px-4 pb-4">
          {details}
        </div>
      ) : null}
    </Disclosing>
  );
}

/** What a section shows until it is read: its group, with one line that says so. */
export function SettingsLoading({ children }: { children: React.ReactNode }) {
  return (
    <SettingsGroup>
      <SettingsRow description={<span role="status">{children}</span>} />
    </SettingsGroup>
  );
}
