import { accountParityZhCN } from './accountParity.zh-CN';
import { setupRecoveryZhCN } from './setupRecovery.zh-CN';
import { termsReaderZhCN } from './termsReader.zh-CN';
import { providerSignInZhCN } from './providerSignIn.zh-CN';
import { sessionGateZhCN } from './sessionGate.zh-CN';
import { accountsZhCN } from './accounts.zh-CN';
import { commonZhCN } from './common.zh-CN';
import { siteFooterZhCN } from './siteFooter.zh-CN';
import { notFoundZhCN } from './notFound.zh-CN';
import { pageTitlesZhCN } from './pageTitles.zh-CN';
import { landingZhCN } from './landing.zh-CN';
import { countsZhCN } from './counts.zh-CN';
import { environmentZhCN } from './environment.zh-CN';
import { environmentNamesZhCN } from './environmentNames.zh-CN';
import { environmentActionsZhCN } from './environmentActions.zh-CN';
import { conversationPageZhCN } from './conversationPage.zh-CN';
import { panelsLoadingZhCN } from './panelsLoading.zh-CN';
import { chatStepsZhCN } from './chatSteps.zh-CN';
import { conversationActivityZhCN } from './conversationActivity.zh-CN';
import { metricsZhCN } from './metrics.zh-CN';
import { trajectoryZhCN } from './trajectory.zh-CN';
import { backgroundCommandsZhCN } from './backgroundCommands.zh-CN';
import { taskPageZhCN } from './taskPage.zh-CN';
import { workspacePanesZhCN } from './workspacePanes.zh-CN';
import { appShellZhCN } from './appShell.zh-CN';
import { sidebarZhCN } from './sidebar.zh-CN';
import { sidebarTimeZhCN } from './sidebarTime.zh-CN';
import { homeSuggestionsZhCN } from './homeSuggestions.zh-CN';
import { starterTasksZhCN } from './starterTasks.zh-CN';
import { avatarZhCN } from './avatar.zh-CN';
import { avatarGuideZhCN } from './avatarGuide.zh-CN';
import { settingsZhCN } from './settings.zh-CN';
import { integrationsZhCN } from './integrations.zh-CN';
import { composerZhCN } from './composer.zh-CN';
import { attachmentsZhCN } from './attachments.zh-CN';
import { modelConnectionsZhCN } from './modelConnections.zh-CN';
import { modelSetupZhCN } from './modelSetup.zh-CN';
import { nimboZhCN } from './nimbo.zh-CN';
import { modelSignInZhCN } from './modelSignIn.zh-CN';
import { modelSourcesZhCN } from './modelSources.zh-CN';
import { providedModelsZhCN } from './providedModels.zh-CN';
import { subscriptionSignInZhCN } from './subscriptionSignIn.zh-CN';
import { modelSelectionZhCN } from './modelSelection.zh-CN';
import { contextRequestZhCN } from './contextRequest.zh-CN';
import { commandExecutionsZhCN } from './commandExecutions.zh-CN';
import { companionsZhCN } from './companions.zh-CN';
import { sandboxIncidentsZhCN } from './sandboxIncidents.zh-CN';
import { contextParityZhCN } from './contextParity.zh-CN';
import { contextDashboardZhCN } from './contextDashboard.zh-CN';
import { contextMeterZhCN } from './contextMeter.zh-CN';
import { filesZhCN } from './files.zh-CN';
import { contextZhCN } from './context.zh-CN';
import { usageZhCN } from './usage.zh-CN';
import { notificationsZhCN } from './notifications.zh-CN';
import { taskListZhCN } from './taskList.zh-CN';
import { archiveZhCN } from './archive.zh-CN';
import { turnNavigationZhCN } from './turnNavigation.zh-CN';
import { conversationZhCN } from './conversation.zh-CN';
import { newTaskZhCN } from './newTask.zh-CN';
import { projectsZhCN } from './projects.zh-CN';
import { sourceControlNoticeZhCN } from './sourceControlNotice.zh-CN';
import { repositoryCreateZhCN } from './repositoryCreate.zh-CN';
import { temporaryWorkspaceZhCN } from './temporaryWorkspace.zh-CN';
import { composerCommandsZhCN } from './composerCommands.zh-CN';
import { pluginsZhCN } from './plugins.zh-CN';
import { pluginSelectionZhCN } from './pluginSelection.zh-CN';
import { skillsZhCN } from './skills.zh-CN';
import { skillLibraryZhCN } from './skillLibrary.zh-CN';
import { forkBlockedZhCN } from './forkBlocked.zh-CN';
import { restoreZhCN } from './restore.zh-CN';
import { forkDialogZhCN } from './forkDialog.zh-CN';
import { sideChatsZhCN } from './sideChats.zh-CN';
import { forkRefusedZhCN } from './forkRefused.zh-CN';
import { restoreDialogZhCN } from './restoreDialog.zh-CN';
import { queueStallZhCN } from './queueStall.zh-CN';
import { goalZhCN } from './goal.zh-CN';
import { gettingStartedZhCN } from './gettingStarted.zh-CN';
import { firstRunZhCN } from './firstRun.zh-CN';
import { mcpSessionZhCN } from './mcpSession.zh-CN';
import { mcpServersZhCN } from './mcpServers.zh-CN';
import { mcpAddZhCN } from './mcpAdd.zh-CN';
import { mcpServiceZhCN } from './mcpService.zh-CN';
import { messageQueueZhCN } from './messageQueue.zh-CN';
import { teamsZhCN } from './teams.zh-CN';
import { guidedSignInZhCN } from './guidedSignIn.zh-CN';
import { keptSignInsZhCN } from './keptSignIns.zh-CN';
import { sshServersZhCN } from './sshServers.zh-CN';
import { settingsNavigationZhCN } from './settingsNavigation.zh-CN';
import { connectionStatusZhCN } from './connectionStatus.zh-CN';
import { sectionHeadsZhCN } from './sectionHeads.zh-CN';
import { trajectoryStepsZhCN } from './trajectorySteps.zh-CN';
import { environmentEditorZhCN } from './environmentEditor.zh-CN';

/**
 * Chinese strings for all user-facing and public routes. Admin-only strings live in
 * `zh-CN-admin.ts` so regular pages never download them.
 */
export const zhCNCore = {
  ...accountParityZhCN,
  ...setupRecoveryZhCN,
  ...termsReaderZhCN,
  ...providerSignInZhCN,
  ...sessionGateZhCN,
  ...accountsZhCN,
  ...commonZhCN,
  ...siteFooterZhCN,
  ...notFoundZhCN,
  ...pageTitlesZhCN,
  ...landingZhCN,
  ...countsZhCN,
  ...environmentZhCN,
  ...environmentNamesZhCN,
  ...environmentActionsZhCN,
  ...conversationPageZhCN,
  ...panelsLoadingZhCN,
  ...chatStepsZhCN,
  ...conversationActivityZhCN,
  ...metricsZhCN,
  ...trajectoryZhCN,
  ...backgroundCommandsZhCN,
  ...taskPageZhCN,
  ...workspacePanesZhCN,
  ...appShellZhCN,
  ...sidebarZhCN,
  ...sidebarTimeZhCN,
  ...homeSuggestionsZhCN,
  ...starterTasksZhCN,
  ...avatarZhCN,
  ...avatarGuideZhCN,
  ...settingsZhCN,
  ...integrationsZhCN,
  ...composerZhCN,
  ...attachmentsZhCN,
  ...modelConnectionsZhCN,
  ...modelSetupZhCN,
  ...nimboZhCN,
  ...modelSignInZhCN,
  ...modelSourcesZhCN,
  ...providedModelsZhCN,
  ...subscriptionSignInZhCN,
  ...modelSelectionZhCN,
  ...contextRequestZhCN,
  ...commandExecutionsZhCN,
  ...companionsZhCN,
  ...sandboxIncidentsZhCN,
  ...contextParityZhCN,
  ...contextDashboardZhCN,
  ...contextMeterZhCN,
  ...filesZhCN,
  ...contextZhCN,
  ...usageZhCN,
  ...notificationsZhCN,
  ...taskListZhCN,
  ...archiveZhCN,
  ...turnNavigationZhCN,
  ...conversationZhCN,
  ...newTaskZhCN,
  ...projectsZhCN,
  ...sourceControlNoticeZhCN,
  ...repositoryCreateZhCN,
  ...temporaryWorkspaceZhCN,
  ...composerCommandsZhCN,
  ...pluginsZhCN,
  ...pluginSelectionZhCN,
  ...skillsZhCN,
  ...skillLibraryZhCN,
  ...forkBlockedZhCN,
  ...restoreZhCN,
  ...forkDialogZhCN,
  ...forkRefusedZhCN,
  ...sideChatsZhCN,
  ...restoreDialogZhCN,
  ...queueStallZhCN,
  ...goalZhCN,
  ...gettingStartedZhCN,
  ...firstRunZhCN,
  ...mcpSessionZhCN,
  ...mcpServersZhCN,
  ...mcpAddZhCN,
  ...mcpServiceZhCN,
  ...messageQueueZhCN,
  ...teamsZhCN,
  ...guidedSignInZhCN,
  ...keptSignInsZhCN,
  ...sshServersZhCN,
  ...settingsNavigationZhCN,
  ...connectionStatusZhCN,
  ...sectionHeadsZhCN,
  ...trajectoryStepsZhCN,
  ...environmentEditorZhCN,
} as const;
