import { english } from '../english';
import { countsEn } from './counts';
import { environmentNamesEn } from './environmentNames';
import { panelsLoadingEn } from './panelsLoading';
import { backgroundCommandsEn } from './backgroundCommands';
import { sidebarEn } from './sidebar';
import { sidebarTimeEn } from './sidebarTime';
import { composerEn } from './composer';
import { attachmentsEn } from './attachments';
import { modelSourcesEn } from './modelSources';
import { subscriptionSignInEn } from './subscriptionSignIn';
import { contextMeterEn } from './contextMeter';
import { notificationsEn } from './notifications';
import { taskListEn } from './taskList';
import { archiveEn } from './archive';
import { turnNavigationEn } from './turnNavigation';
import { conversationEn } from './conversation';
import { newTaskEn } from './newTask';
import { temporaryWorkspaceEn } from './temporaryWorkspace';
import { pluginsEn } from './plugins';
import { skillsEn } from './skills';
import { gettingStartedEn } from './gettingStarted';
import { firstRunEn } from './firstRun';
import { sectionHeadsEn } from './sectionHeads';
import { connectionStatusEn } from './connectionStatus';

/** The strings that ship with every page of the app: its frame, New task and what both share. */
export const agentsEn = english({
  ...countsEn,
  ...environmentNamesEn,
  ...panelsLoadingEn,
  ...backgroundCommandsEn,
  ...sidebarEn,
  ...sidebarTimeEn,
  ...composerEn,
  ...attachmentsEn,
  ...modelSourcesEn,
  ...subscriptionSignInEn,
  ...contextMeterEn,
  ...notificationsEn,
  ...taskListEn,
  ...archiveEn,
  ...turnNavigationEn,
  ...conversationEn,
  ...newTaskEn,
  ...temporaryWorkspaceEn,
  ...pluginsEn,
  ...skillsEn,
  ...gettingStartedEn,
  ...firstRunEn,
  ...sectionHeadsEn,
  ...connectionStatusEn,
} as const);
