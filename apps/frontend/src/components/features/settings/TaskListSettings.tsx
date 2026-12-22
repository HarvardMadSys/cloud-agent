'use client';

import { useAuth, useT } from '@/components/providers';
import { useSidebarFoldPreference } from '@/components/features/agents/sidebar/sidebarFoldPreference';

/** Whether the task list folds away as a run starts: off unless the owner turns it on. */
export function TaskListSettings() {
  const { state } = useAuth();
  const userId = state.user?.id;
  const t = useT();
  const [foldOnStart, setFoldOnStart] = useSidebarFoldPreference(userId);

  return (
    <section aria-labelledby="settings-task-list" className="ui-card mt-4 bg-surface p-3 sm:p-4">
      <h2 id="settings-task-list" className="text-base font-semibold text-foreground">
        {t('settings.taskList.title')}
      </h2>
      <label className="mt-3 flex min-h-11 items-center gap-2 text-sm text-foreground">
        <input
          type="checkbox"
          checked={foldOnStart}
          onChange={(event) => setFoldOnStart(event.target.checked)}
          disabled={!userId}
          aria-describedby="settings-task-list-fold-help"
          className="h-4 w-4 accent-crimson"
        />
        {t('settings.taskList.foldOnStart')}
      </label>
      <p id="settings-task-list-fold-help" className="text-sm leading-6 text-secondary">
        {t('settings.taskList.foldOnStartHelp')}
      </p>
    </section>
  );
}
