import { accountsZh } from './accounts.zh-CN';
import { landingZh } from './landing.zh-CN';
import { countsZhCN } from './counts.zh-CN';
import { environmentZhCN } from './environment.zh-CN';
import { environmentActionsZhCN } from './environmentActions.zh-CN';
import { taskPageZhCN } from './taskPage.zh-CN';
import { appShellZhCN } from './appShell.zh-CN';
import { sidebarZhCN } from './sidebar.zh-CN';
import { sidebarTimeZhCN } from './sidebarTime.zh-CN';
import { homeSuggestionsZhCN } from './homeSuggestions.zh-CN';
import { avatarZhCN } from './avatar.zh-CN';
import { settingsZhCN } from './settings.zh-CN';
import { integrationsZhCN } from './integrations.zh-CN';
import { composerZhCN } from './composer.zh-CN';
import { attachmentsZhCN } from './attachments.zh-CN';
import { modelSelectionZhCN } from './modelSelection.zh-CN';
import { usageZhCN } from './usage.zh-CN';
import { notificationsZhCN } from './notifications.zh-CN';
import { taskListZhCN } from './taskList.zh-CN';
import { archiveZhCN } from './archive.zh-CN';
import { turnNavigationZhCN } from './turnNavigation.zh-CN';
import { conversationZhCN } from './conversation.zh-CN';
import { newTaskZhCN } from './newTask.zh-CN';
import { repositoryCreateZhCN } from './repositoryCreate.zh-CN';
import { temporaryWorkspaceZhCN } from './temporaryWorkspace.zh-CN';
import { composerCommandsZhCN } from './composerCommands.zh-CN';
import { pluginsZhCN } from './plugins.zh-CN';
import { skillsZhCN } from './skills.zh-CN';
import { goalZhCN } from './goal.zh-CN';
import { gettingStartedZhCN } from './gettingStarted.zh-CN';
import { firstRunZhCN } from './firstRun.zh-CN';
import { messageQueueZhCN } from './messageQueue.zh-CN';
import { teamsZhCN } from './teams.zh-CN';
import { sshServersZhCN } from './sshServers.zh-CN';

import type { TranslationKey } from './en';

/**
 * Simplified Chinese.
 *
 * Typed as a *total* map over `TranslationKey`, so this file cannot fall
 * behind: a new English string breaks the build here until it is translated.
 *
 * Product nouns that this team says in English — "Agent" — stay in English
 * rather than being rendered 智能体. Translating the word people actually use
 * in standup makes the UI harder to talk about, not easier to read.
 *
 * Each area file's Chinese is in the `.zh-CN.ts` file beside it, imported only
 * here, so that only readers of Chinese download it (see `../translate.ts`).
 */
export const zhCN: Record<TranslationKey, string> = {
  ...accountsZh,
  ...landingZh,
  ...countsZhCN,
  ...environmentZhCN,
  ...environmentActionsZhCN,
  ...taskPageZhCN,
  ...appShellZhCN,
  ...sidebarZhCN,
  ...sidebarTimeZhCN,
  ...homeSuggestionsZhCN,
  ...avatarZhCN,
  ...settingsZhCN,
  ...integrationsZhCN,
  ...composerZhCN,
  ...attachmentsZhCN,
  ...modelSelectionZhCN,
  ...usageZhCN,
  ...notificationsZhCN,
  ...taskListZhCN,
  ...archiveZhCN,
  ...turnNavigationZhCN,
  ...conversationZhCN,
  ...newTaskZhCN,
  ...repositoryCreateZhCN,
  ...temporaryWorkspaceZhCN,
  ...composerCommandsZhCN,
  ...pluginsZhCN,
  ...skillsZhCN,
  ...goalZhCN,
  ...gettingStartedZhCN,
  ...firstRunZhCN,
  ...messageQueueZhCN,
  ...teamsZhCN,
  ...sshServersZhCN,
};
