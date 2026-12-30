'use client';

import Link from 'next/link';
import type { ComponentProps, ReactNode } from 'react';

import { ROW_INFO, SETTING_ROW_BOX } from '@/components/features/admin/values/SettingRowsOutline';
import { About } from '@/components/ui/About';
import { buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';

import { useKeepsWayBack } from '../../servers/add/fromAddServer';

/** What follows the box of a row. */
export type RowBox = Pick<ComponentProps<'div'>, 'ref' | 'onFocus'>;

/** A row for what is changed in another place: what it is now, and the way there. */
export function PageRow({
  label,
  about,
  href,
  verb = 'Manage',
  note,
  error,
  actions,
  box,
  children,
}: {
  label: string;
  about?: string;
  href: string;
  /** On the link to the place, whose name is this with `label`. */
  verb?: string;
  /** What to know, under the name. */
  note?: ReactNode;
  error?: string | null;
  /** Before the way to the page. */
  actions?: ReactNode;
  box?: RowBox;
  children: ReactNode;
}) {
  const keepWayBack = useKeepsWayBack();
  // The value and its buttons go under the name and its note where they do not fit beside them. A
  // value alone goes there on the narrowest phones, and is broken into lines on others.
  const wraps = Boolean(note || error || actions);
  return (
    <div {...box} className={`text-sm ${SETTING_ROW_BOX}`}>
      <div
        className={`flex flex-wrap items-center gap-x-6 gap-y-2 ${
          wraps ? '' : 'min-[360px]:grid min-[360px]:grid-cols-[auto_minmax(0,1fr)]'
        }`}
      >
        <div className="min-w-0">
          <div className="flex items-center leading-5">
            <span className="font-medium">{label}</span>
            {about ? (
              <About name={label} className={ROW_INFO}>
                {about}
              </About>
            ) : null}
          </div>
          {note ? (
            <p className="text-xs leading-4 text-status-warning [overflow-wrap:anywhere]">{note}</p>
          ) : null}
          {error ? <ErrorText>{error}</ErrorText> : null}
        </div>
        <div
          className={`ml-auto flex min-w-0 max-w-full items-center justify-end gap-2 ${
            actions ? 'flex-wrap' : ''
          }`}
        >
          {children ? (
            <span className="min-w-0 text-right leading-5 [overflow-wrap:anywhere]">
              {children}
            </span>
          ) : null}
          {actions}
          <Link
            href={keepWayBack(href)}
            aria-label={`${verb} ${label}`}
            className={`${buttonClass('secondary', 'sm')} shrink-0`}
          >
            {verb}
          </Link>
        </div>
      </div>
    </div>
  );
}
