'use client';

import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useSectionPath } from '@/components/features/agents/sectionOpening';
import {
  SectionGroup,
  SectionRow,
  SectionSidebar,
  type SectionSidebarProps,
} from '@/components/features/agents/sidebar/SectionSidebar';
import { SETTINGS_PATHS } from './navigation';
import { usePreloadedSettings } from './usePreloadedSettings';

const GROUPS = [
  {
    label: 'settings.navigation',
    items: [
      { href: SETTINGS_PATHS.profile, label: 'settings.general' },
      { href: SETTINGS_PATHS.account, label: 'security.title' },
      { href: SETTINGS_PATHS.models, label: 'settings.models.title' },
      { href: SETTINGS_PATHS.memory, label: 'settings.memory.title' },
      { href: SETTINGS_PATHS.shortcuts, label: 'settings.shortcuts.title' },
      { href: SETTINGS_PATHS.usage, label: 'settings.usage.title' },
    ],
  },
  {
    label: 'settings.connections',
    items: [
      { href: SETTINGS_PATHS.plugins, label: 'settings.plugins' },
      { href: SETTINGS_PATHS.integrations, label: 'settings.integrations' },
      { href: SETTINGS_PATHS.ssh, label: 'settings.ssh' },
      { href: SETTINGS_PATHS.environments, label: 'settings.environments' },
      { href: SETTINGS_PATHS.teams, label: 'teams.title' },
    ],
  },
] as const;

export function SettingsSidebar({ collapsed, ...shell }: SectionSidebarProps) {
  const t = useT();
  const pathname = useSectionPath();
  usePreloadedSettings(useSignedInAccount());
  if (collapsed) return null;
  return (
    <SectionSidebar
      {...shell}
      label={t('settings.navigation')}
      resizeLabel={t('settings.resizeNavigation')}
      current={pathname}
      foot={
        <SectionRow href={SETTINGS_PATHS.help} current={pathname === SETTINGS_PATHS.help}>
          {t('gettingStarted.title')}
        </SectionRow>
      }
    >
      {GROUPS.map((group) => (
        <SectionGroup key={group.label} label={t(group.label)}>
          {group.items.map(({ href, label }) => (
            <SectionRow key={href} href={href} current={pathname === href}>
              {t(label)}
            </SectionRow>
          ))}
        </SectionGroup>
      ))}
    </SectionSidebar>
  );
}
