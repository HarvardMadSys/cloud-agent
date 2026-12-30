'use client';

import { useId } from 'react';
import { SectionRow } from '@/components/features/agents/sidebar/SectionSidebar';
import { SIDEBAR_SECTION_LABEL } from '@/components/features/agents/sidebar/SidebarBrand';
import { ADMIN_SECTION_GROUPS, ADMIN_SECTIONS_LABEL, type AdminSectionKey } from './adminSections';

/**
 * The admin sections in a row, in their groups, for the notice shown without a sidebar. The console
 * is in English only.
 */
export function AdminSectionLinks({
  current,
  className = '',
}: {
  current: AdminSectionKey | null;
  className?: string;
}) {
  const groupId = useId();
  return (
    <nav
      lang="en"
      aria-label={ADMIN_SECTIONS_LABEL}
      className={`flex flex-wrap items-end gap-x-4 gap-y-2 ${className}`}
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
              <p id={nameId} className={`px-2 pb-1 pt-1 ${SIDEBAR_SECTION_LABEL}`}>
                {group.name}
              </p>
            )}
            <div className="flex flex-wrap gap-px">
              {group.sections.map((item) => (
                <SectionRow key={item.key} href={item.href} current={current === item.key}>
                  {item.label}
                </SectionRow>
              ))}
            </div>
          </div>
        );
      })}
    </nav>
  );
}
