'use client';

import { useT } from '@/components/providers';
import { NimboSettings } from './NimboSettings';
import { NotificationSettings } from './NotificationSettings';
import { ProfileSettings } from './ProfileSettings';
import { SettingsPage } from '@/components/ui/SettingsPage';
import { TaskListSettings } from './TaskListSettings';
import '@/lib/i18n/dictionaries/settings';

export function MySettingsView() {
  const t = useT();
  return (
    <SettingsPage title={t('settings.general')}>
      <ProfileSettings />
      <NotificationSettings />
      <TaskListSettings />
      <NimboSettings />
    </SettingsPage>
  );
}
