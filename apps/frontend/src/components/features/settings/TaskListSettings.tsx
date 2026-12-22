'use client';

import { useAuth, useT } from '@/components/providers';
import { SettingsGroup, SettingsRow, SettingsSection, Switch } from './layout';
import { useSidebarFoldPreference } from '@/components/features/agents/sidebar/sidebarFoldPreference';

/** Whether the task list folds away as a run starts: off unless the owner turns it on. */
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
          description={t('settings.taskList.foldOnStartHelp')}
          descriptionId="settings-task-list-fold-help"
        >
          <Switch
            checked={foldOnStart}
            onChange={setFoldOnStart}
            disabled={!userId}
            aria-labelledby="settings-task-list-fold"
            aria-describedby="settings-task-list-fold-help"
          />
        </SettingsRow>
      </SettingsGroup>
    </SettingsSection>
  );
}
