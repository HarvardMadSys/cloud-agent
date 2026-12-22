'use client';

import Link from 'next/link';
import type { ComponentProps } from 'react';
import { openSection } from './sectionOpening';

/**
 * A link to a section of the shell: Archived, a settings page or an admin page. A click draws the
 * section at once (`sectionOpening.ts`). These pages read their data in the browser, so a route's
 * payload is the same for every account and small; it is fetched whole while the link is in view,
 * and a click then usually asks the web server for nothing.
 */
export function SectionLink({
  href,
  ...props
}: Omit<ComponentProps<typeof Link>, 'href' | 'prefetch' | 'onNavigate'> & { href: string }) {
  return (
    <Link
      {...props}
      href={href}
      prefetch
      // Not called for a click that opens a new tab or downloads.
      onNavigate={(event) => {
        if (openSection(href)) event.preventDefault();
      }}
    />
  );
}
