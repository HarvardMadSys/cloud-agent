'use client';

import { useT } from '@/components/providers';
import { NotificationSettings } from './NotificationSettings';
import { ProfileSettings } from './ProfileSettings';
import { SettingsPage } from './SettingsPage';
import { TaskListSettings } from './TaskListSettings';

export function MySettingsView() {
  const t = useT();
  return (
    <SettingsPage title={t('settings.title')} description={t('settings.personalDescription')}>
      <ProfileSettings />
      <NotificationSettings />
      <TaskListSettings />
    </SettingsPage>
  );
}
