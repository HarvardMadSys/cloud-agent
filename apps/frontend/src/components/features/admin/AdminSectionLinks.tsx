'use client';

import Link from 'next/link';
import { useId } from 'react';
import { ADMIN_SECTION_GROUPS, type AdminSectionKey } from './adminSections';

/**
 * The admin sections as links, in their groups, with `current` marked. The
 * sidebar lists them down its length; the notice shown when the console cannot
 * read the session has no sidebar beside it, and lists them in a row instead.
 * The console's own names are English, so the list says so.
 */
export function AdminSectionLinks({
  current,
  layout,
  className = '',
}: {
  current: AdminSectionKey | null;
  layout: 'list' | 'row';
  className?: string;
}) {
  const groupId = useId();
  const row = layout === 'row';
  // A turn's page belongs to Activity.
  const marked = current === 'runs' ? 'activity' : current;
  return (
    <nav
      lang="en"
      aria-label="Admin sections"
      className={`${row ? 'flex flex-wrap items-end gap-x-4 gap-y-2' : 'space-y-3'} ${className}`}
    >
      {ADMIN_SECTION_GROUPS.map((group, index) => {
        const nameId = `${groupId}-${index}`;
        return (
          <div
            key={group.sections[0].key}
            role={group.name ? 'group' : undefined}
            aria-labelledby={group.name ? nameId : undefined}
          >
            {group.name && (
              <p id={nameId} className="px-3 pb-1 pt-1 text-[12px] font-medium text-secondary">
                {group.name}
              </p>
            )}
            <div className={row ? 'flex flex-wrap gap-px' : 'space-y-px'}>
              {group.sections.map((item) => {
                const active = marked === item.key;
                return (
                  <Link
                    key={item.key}
                    href={item.href}
                    aria-current={active ? 'page' : undefined}
                    className={`ui-focus-ring flex min-h-9 items-center rounded-lg px-3 py-1.5 text-sm transition-colors [@media(pointer:coarse)]:min-h-11 ${
                      active
                        ? 'bg-surface-raised font-medium text-foreground shadow-xs ring-1 ring-inset ring-border/80'
                        : 'text-foreground hover:bg-surface-hover'
                    }`}
                  >
                    {item.label}
                  </Link>
                );
              })}
            </div>
          </div>
        );
      })}
    </nav>
  );
}
