import { accountsEn } from './accounts';
import { landingEn } from './landing';
import { countsEn } from './counts';
import { environmentEn } from './environment';
import { environmentActionsEn } from './environmentActions';
import { taskPageEn } from './taskPage';
import { appShellEn } from './appShell';
import { sidebarEn } from './sidebar';
import { sidebarTimeEn } from './sidebarTime';
import { homeSuggestionsEn } from './homeSuggestions';
import { avatarEn } from './avatar';
import { settingsEn } from './settings';
import { integrationsEn } from './integrations';
import { composerEn } from './composer';
import { attachmentsEn } from './attachments';
import { modelSelectionEn } from './modelSelection';
import { usageEn } from './usage';
import { notificationsEn } from './notifications';
import { taskListEn } from './taskList';
import { archiveEn } from './archive';
import { turnNavigationEn } from './turnNavigation';
import { conversationEn } from './conversation';
import { newTaskEn } from './newTask';
import { repositoryCreateEn } from './repositoryCreate';
import { temporaryWorkspaceEn } from './temporaryWorkspace';
import { composerCommandsEn } from './composerCommands';
import { pluginsEn } from './plugins';
import { skillsEn } from './skills';
import { goalEn } from './goal';
import { gettingStartedEn } from './gettingStarted';
import { firstRunEn } from './firstRun';
import { messageQueueEn } from './messageQueue';
import { teamsEn } from './teams';
import { sshServersEn } from './sshServers';

/**
 * The source dictionary.
 *
 * English is the key set: every other language is typed as a total map over
 * these keys, so adding a string here fails the type-check until it has been
 * translated everywhere. That is deliberate — a language that silently falls
 * back for half its screens is worse than one we never shipped, because the
 * reader cannot tell the difference between "untranslated" and "broken".
 *
 * Placeholders are `{name}` and are substituted by `translate()`.
 *
 * The keys live in the area files imported above, each named for the part of
 * the product its strings belong to; this object only spreads them.
 */
export const en = {
  ...accountsEn,
  ...landingEn,
  ...countsEn,
  ...environmentEn,
  ...environmentActionsEn,
  ...taskPageEn,
  ...appShellEn,
  ...sidebarEn,
  ...sidebarTimeEn,
  ...homeSuggestionsEn,
  ...avatarEn,
  ...settingsEn,
  ...integrationsEn,
  ...composerEn,
  ...attachmentsEn,
  ...modelSelectionEn,
  ...usageEn,
  ...notificationsEn,
  ...taskListEn,
  ...archiveEn,
  ...turnNavigationEn,
  ...conversationEn,
  ...newTaskEn,
  ...repositoryCreateEn,
  ...temporaryWorkspaceEn,
  ...composerCommandsEn,
  ...pluginsEn,
  ...skillsEn,
  ...goalEn,
  ...gettingStartedEn,
  ...firstRunEn,
  ...messageQueueEn,
  ...teamsEn,
  ...sshServersEn,
} as const;

export type TranslationKey = keyof typeof en;
