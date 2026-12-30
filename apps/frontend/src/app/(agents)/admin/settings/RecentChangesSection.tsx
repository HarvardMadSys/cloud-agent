'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Bone } from '@/components/ui/Bone';
import { Section } from '@/components/ui/Section';

import { HEAD_LINK } from '../console';
import { Outlined } from '../outlines';
import { RECENT_SAVES } from '../reads/settings';

export const RECENT_CHANGE_ROW =
  'grid min-h-[57px] grid-cols-[minmax(0,1fr)_auto] content-center gap-x-4 gap-y-0.5 border-b border-border/60 py-[9px] text-sm leading-5';

const OUTLINE = Array.from({ length: RECENT_SAVES }, (_, index) => (
  <div key={index} className={RECENT_CHANGE_ROW}>
    <Bone className="my-1 h-3 w-40" />
    <Bone className="my-1 h-3 w-16" />
    <Bone className="my-1 h-3 w-28" />
    <Bone className="my-1 h-3 w-16" />
  </div>
));

/** The section of the newest changes, or its outline while they, or its code, are on their way. */
export function RecentChangesSection({
  loading,
  children,
}: {
  loading: boolean;
  children: ReactNode;
}) {
  return (
    <Section
      title="Recently changed"
      className="mt-9"
      actions={
        <Link href="/admin/audit" className={HEAD_LINK}>
          Audit log
        </Link>
      }
    >
      <div className="-mt-2">
        <Outlined
          name="admin:recent-changes"
          loading={loading}
          label="Loading the newest changes…"
          outline={OUTLINE}
        >
          {children}
        </Outlined>
      </div>
    </Section>
  );
}
