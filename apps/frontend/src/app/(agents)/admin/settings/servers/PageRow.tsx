'use client';

import Link from 'next/link';
import type { ComponentProps, ReactNode } from 'react';

import { SETTING_ROW_BOX } from '@/components/features/admin/values/SettingRowsOutline';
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
  const columns = actions
    ? 'gap-y-2 sm:grid-cols-[minmax(8rem,1fr)_minmax(0,auto)]'
    : 'grid-cols-[auto_minmax(0,1fr)]';
  return (
    <div {...box} className={`text-sm ${SETTING_ROW_BOX} ${columns}`}>
      <div className="min-w-0">
        <div className="flex items-center gap-1 leading-5">
          <span className="font-medium">{label}</span>
          {about ? <About name={label}>{about}</About> : null}
        </div>
        {note ? <p className="text-xs leading-4 text-status-warning">{note}</p> : null}
        {error ? <ErrorText>{error}</ErrorText> : null}
      </div>
      <div className={`flex min-w-0 items-center justify-end gap-2 ${actions ? 'flex-wrap' : ''}`}>
        {children ? (
          <span className="min-w-0 text-right leading-5 [overflow-wrap:anywhere]">{children}</span>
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
  );
}
