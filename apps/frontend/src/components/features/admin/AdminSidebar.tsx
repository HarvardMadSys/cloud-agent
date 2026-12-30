'use client';

import { useT } from '@/components/providers';
import { useSectionPath } from '@/components/features/agents/sectionOpening';
import {
  SectionGroup,
  SectionRow,
  SectionSidebar,
  type SectionSidebarProps,
} from '@/components/features/agents/sidebar/SectionSidebar';
import { ADMIN_SECTION_GROUPS, ADMIN_SECTIONS_LABEL, adminSectionAt } from './adminSections';
import { PaletteButton } from './palette/PaletteButton';

/** The admin sections in the sidebar. The console is in English only. */
export function AdminSidebar({ collapsed, ...shell }: SectionSidebarProps) {
  const t = useT();
  const current = adminSectionAt(useSectionPath())?.key ?? null;
  if (collapsed) return null;
  return (
    <SectionSidebar
      {...shell}
      label={t('nav.admin')}
      navLabel={ADMIN_SECTIONS_LABEL}
      navLang="en"
      resizeLabel={t('nav.resizeAdminSections')}
      current={current}
      top={<PaletteButton />}
    >
      {ADMIN_SECTION_GROUPS.map((group) => (
        <SectionGroup key={group.sections[0].key} label={group.name}>
          {group.sections.map(({ key, href, label }) => (
            <SectionRow key={key} href={href} current={current === key}>
              {label}
            </SectionRow>
          ))}
        </SectionGroup>
      ))}
    </SectionSidebar>
  );
}
