'use client';

import { Switch } from '@/components/ui/Switch';
import { useAuth, useT } from '@/components/providers';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { useSidebarFoldPreference } from '@/components/features/agents/sidebar/sidebarFoldPreference';

export function TaskListSettings() {
  const { state } = useAuth();
  const userId = state.user?.id;
  const t = useT();
  const [foldOnStart, setFoldOnStart] = useSidebarFoldPreference(userId);

  return (
    <SettingsSection id="settings-task-list" title={t('settings.taskList.title')}>
      <SettingsGroup>
        <SettingsRow
          title={t('settings.taskList.foldOnStart')}
          titleId="settings-task-list-fold"
          about={t('settings.taskList.foldOnStartHelp')}
        >
          <Switch
            checked={foldOnStart}
            onChange={setFoldOnStart}
            disabled={!userId}
            aria-labelledby="settings-task-list-fold"
          />
        </SettingsRow>
      </SettingsGroup>
    </SettingsSection>
  );
}
