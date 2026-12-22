'use client';

import { useId } from 'react';
import { SectionLink } from '@/components/features/agents/SectionLink';
import { sidebarNavItem } from '@/components/features/agents/sidebar/sidebarNavItem';
import { ADMIN_SECTION_GROUPS, type AdminSectionKey } from './adminSections';

/**
 * The admin sections as links, in their groups: a list in the sidebar, a row in the notice shown
 * without one. The console is in English only.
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
              <p id={nameId} className="px-2 pb-1 pt-1 text-[12px] font-medium text-secondary">
                {group.name}
              </p>
            )}
            <div className={row ? 'flex flex-wrap gap-px' : 'space-y-px'}>
              {group.sections.map((item) => {
                const active = current === item.key;
                return (
                  <SectionLink
                    key={item.key}
                    href={item.href}
                    aria-current={active ? 'page' : undefined}
                    className={sidebarNavItem(active)}
                  >
                    {item.label}
                  </SectionLink>
                );
              })}
            </div>
          </div>
        );
      })}
    </nav>
  );
}
