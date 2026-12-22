'use client';

import Link from 'next/link';
import { BrandMark } from '@/components/BrandMark';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';

/** A small heading over a group of sidebar rows. */
export const SIDEBAR_SECTION_LABEL = 'text-[12px] font-medium text-muted';

/**
 * The sidebar's top row while it is open beside the page, where the window has no header: the app's
 * name, the organisation's under it, and the control that folds the sidebar. It is as tall as the
 * task page's header, so the two line up.
 */
export function SidebarBrand({ action }: { action: React.ReactNode }) {
  const { branding } = useSiteConfig();
  // The shell hands the toggle over only where this row belongs: a phone's header holds the name
  // and toggle itself.
  if (!action) return null;
  return (
    <div className="flex h-[52px] shrink-0 items-center justify-between gap-2 pl-4 pr-2">
      {branding.orgName ? (
        <div className="group flex min-w-0 items-center gap-[9px]">
          {/* The name beside it is the link a keyboard or screen reader uses. */}
          <Link href="/" tabIndex={-1} aria-hidden="true" className="shrink-0 rounded-md">
            <BrandMark className="h-[22px] w-[22px] transition-transform group-hover:-rotate-6" />
          </Link>
          <div className="flex min-w-0 flex-col">
            <Link
              href="/"
              className="ui-focus-ring truncate rounded-sm text-sm font-semibold leading-[18px] tracking-[-0.01em] text-foreground"
            >
              {branding.appName}
            </Link>
            {/* An empty `href` would open this page again in a new tab. */}
            {branding.orgUrl ? (
              <a
                href={branding.orgUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="ui-focus-ring truncate rounded-sm text-[12px] leading-4 text-secondary transition-colors hover:text-foreground"
              >
                {branding.orgName}
              </a>
            ) : (
              <span className="truncate text-[12px] leading-4 text-secondary">
                {branding.orgName}
              </span>
            )}
          </div>
        </div>
      ) : (
        <Link
          href="/"
          className="ui-focus-ring group flex min-w-0 items-center gap-[9px] rounded-md text-sm font-semibold tracking-[-0.01em] text-foreground"
        >
          <BrandMark className="h-[22px] w-[22px] transition-transform group-hover:-rotate-6" />
          <span className="truncate">{branding.appName}</span>
        </Link>
      )}
      {action}
    </div>
  );
}

export function NewTaskIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-[15px] w-[15px] shrink-0 text-accent"
      fill="none"
      viewBox="0 0 16 16"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M11 2.5 13.5 5 5.5 13H3v-2.5l8-8Z" />
    </svg>
  );
}
