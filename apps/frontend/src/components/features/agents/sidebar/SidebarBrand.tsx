'use client';

import Link from 'next/link';
import { BrandMark } from '@/components/BrandMark';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';

/**
 * A small heading over a group of sidebar rows: sentence case, in the muted
 * ink, quieter than the rows it names.
 */
export const SIDEBAR_SECTION_LABEL = 'text-[12px] font-medium text-muted';

/**
 * The sidebar's top row while it is open beside the page: the app's mark and
 * name, a link to the tasks' home, and the control that folds the sidebar.
 * The window has no header then, so this row is where the app says what it
 * is. It is as tall as the slim header that takes over when the sidebar is
 * folded, so the name does not move between the two.
 */
export function SidebarBrand({ action }: { action: React.ReactNode }) {
  const { branding } = useSiteConfig();
  // The shell hands the toggle over only where this row belongs: not under a
  // phone's header, which holds the name and the toggle itself.
  if (!action) return null;
  return (
    <div className="flex h-[52px] shrink-0 items-center justify-between gap-2 pl-4 pr-2">
      <Link
        href="/"
        className="ui-focus-ring group flex min-w-0 items-center gap-[9px] rounded-md text-sm font-semibold tracking-[-0.01em] text-foreground"
      >
        <BrandMark className="h-[22px] w-[22px] transition-transform group-hover:-rotate-6" />
        <span className="truncate">{branding.appName}</span>
      </Link>
      {action}
    </div>
  );
}
