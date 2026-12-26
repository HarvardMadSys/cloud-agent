import { sessionGateEn } from './sessionGate';
import { accountsEn } from './accounts';
import { siteFooterEn } from './siteFooter';
import { notFoundEn } from './notFound';
import { pageTitlesEn } from './pageTitles';
import { countsEn } from './counts';
import { environmentEn } from './environment';
import { conversationPageEn } from './conversationPage';
import { metricsEn } from './metrics';
import { backgroundCommandsEn } from './backgroundCommands';
import { appShellEn } from './appShell';
import { sidebarEn } from './sidebar';
import { sidebarTimeEn } from './sidebarTime';
import { homeSuggestionsEn } from './homeSuggestions';
import { avatarEn } from './avatar';
import { composerEn } from './composer';
import { attachmentsEn } from './attachments';
import { modelSignInEn } from './modelSignIn';
import { modelSourcesEn } from './modelSources';
import { subscriptionSignInEn } from './subscriptionSignIn';
import { modelSelectionEn } from './modelSelection';
import { contextMeterEn } from './contextMeter';
import { notificationsEn } from './notifications';
import { taskListEn } from './taskList';
import { archiveEn } from './archive';
import { turnNavigationEn } from './turnNavigation';
import { conversationEn } from './conversation';
import { newTaskEn } from './newTask';
import { projectsEn } from './projects';
import { repositoryCreateEn } from './repositoryCreate';
import { temporaryWorkspaceEn } from './temporaryWorkspace';
import { composerCommandsEn } from './composerCommands';
import { pluginsEn } from './plugins';
import { skillsEn } from './skills';
import { gettingStartedEn } from './gettingStarted';
import { firstRunEn } from './firstRun';
import { settingsNavigationEn } from './settingsNavigation';
import { sectionHeadsEn } from './sectionHeads';
import { connectionStatusEn } from './connectionStatus';
import { trajectoryStepsEn } from './trajectorySteps';

/** The strings that ship with every page: the shell, the new task and what both share. */
export const shellEn = {
  ...sessionGateEn,
  ...accountsEn,
  ...siteFooterEn,
  ...notFoundEn,
  ...pageTitlesEn,
  ...countsEn,
  ...environmentEn,
  ...conversationPageEn,
  ...metricsEn,
  ...backgroundCommandsEn,
  ...appShellEn,
  ...sidebarEn,
  ...sidebarTimeEn,
  ...homeSuggestionsEn,
  ...avatarEn,
  ...composerEn,
  ...attachmentsEn,
  ...modelSignInEn,
  ...modelSourcesEn,
  ...subscriptionSignInEn,
  ...modelSelectionEn,
  ...contextMeterEn,
  ...notificationsEn,
  ...taskListEn,
  ...archiveEn,
  ...turnNavigationEn,
  ...conversationEn,
  ...newTaskEn,
  ...projectsEn,
  ...repositoryCreateEn,
  ...temporaryWorkspaceEn,
  ...composerCommandsEn,
  ...pluginsEn,
  ...skillsEn,
  ...gettingStartedEn,
  ...firstRunEn,
  ...settingsNavigationEn,
  ...sectionHeadsEn,
  ...connectionStatusEn,
  ...trajectoryStepsEn,
} as const;
