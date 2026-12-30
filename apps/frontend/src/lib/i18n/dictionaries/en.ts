import { shellEn } from './shell';
import { agentsEn } from './agents';
import { accountsEn } from './accounts';
import { environmentEn } from './environment';
import { modelSignInEn } from './modelSignIn';
import { metricsEn } from './metrics';
import { trajectoryStepsEn } from './trajectorySteps';
import { conversationPageEn } from './conversationPage';
import { avatarGuideEn } from './avatarGuide';
import { pluginSelectionEn } from './pluginSelection';
import { workspacePanesEn } from './workspacePanes';
import { accountAdminEn } from './accountAdmin';
import { accountImpactEn } from './accountImpact';
import { adminPagesEn } from './adminPages';
import { accountValuesEn } from './accountValues';
import { providedModelsEn } from './providedModels';
import { providerSignInEn } from './providerSignIn';
import { termsReaderEn } from './termsReader';
import { accountParityEn } from './accountParity';
import { setupRecoveryEn } from './setupRecovery';
import { landingEn } from './landing';
import { contextDashboardEn } from './contextDashboard';
import { contextRequestEn } from './contextRequest';
import { commandExecutionsEn } from './commandExecutions';
import { companionsEn } from './companions';
import { sandboxIncidentsEn } from './sandboxIncidents';
import { filesEn } from './files';
import { contextParityEn } from './contextParity';
import { contextEn } from './context';
import { trajectoryEn } from './trajectory';
import { teamsEn } from './teams';
import { usageEn } from './usage';
import { integrationsEn } from './integrations';
import { homeSuggestionsEn } from './homeSuggestions';
import { starterTasksEn } from './starterTasks';
import { projectsEn } from './projects';
import { sourceControlNoticeEn } from './sourceControlNotice';
import { repositoryCreateEn } from './repositoryCreate';
import { guidedSignInEn } from './guidedSignIn';
import { keptSignInsEn } from './keptSignIns';
import { sshServersEn } from './sshServers';
import { settingsEn } from './settings';
import { skillLibraryEn } from './skillLibrary';
import { modelConnectionsEn } from './modelConnections';
import { modelSetupEn } from './modelSetup';
import { nimboEn } from './nimbo';
import { environmentEditorEn } from './environmentEditor';
import { environmentActionsEn } from './environmentActions';
import { taskPageEn } from './taskPage';
import { chatStepsEn } from './chatSteps';
import { conversationActivityEn } from './conversationActivity';
import { mcpSessionEn } from './mcpSession';
import { mcpServersEn } from './mcpServers';
import { mcpAddEn } from './mcpAdd';
import { mcpServiceEn } from './mcpService';
import { messageQueueEn } from './messageQueue';
import { forkBlockedEn } from './forkBlocked';
import { queueStallEn } from './queueStall';
import { restoreEn } from './restore';
import { forkDialogEn } from './forkDialog';
import { sideChatsEn } from './sideChats';
import { forkRefusedEn } from './forkRefused';
import { restoreDialogEn } from './restoreDialog';
import { goalEn } from './goal';

/**
 * English is the key set: every other language is typed as a total map over it, so a string added
 * here fails the type-check until it is translated. Placeholders are `{name}`; see `translate()`.
 *
 * Pages import only its types: a dictionary listed here beside `shellEn` ships with the code that
 * says it (`../english.ts`).
 */
export const en = {
  ...shellEn,
  ...agentsEn,
  ...accountsEn,
  ...environmentEn,
  ...modelSignInEn,
  ...metricsEn,
  ...trajectoryStepsEn,
  ...conversationPageEn,
  ...avatarGuideEn,
  ...pluginSelectionEn,
  ...workspacePanesEn,
  ...accountAdminEn,
  ...accountImpactEn,
  ...adminPagesEn,
  ...accountValuesEn,
  ...providedModelsEn,
  ...providerSignInEn,
  ...termsReaderEn,
  ...accountParityEn,
  ...setupRecoveryEn,
  ...landingEn,
  ...contextDashboardEn,
  ...contextRequestEn,
  ...commandExecutionsEn,
  ...companionsEn,
  ...sandboxIncidentsEn,
  ...filesEn,
  ...contextParityEn,
  ...contextEn,
  ...trajectoryEn,
  ...teamsEn,
  ...usageEn,
  ...integrationsEn,
  ...homeSuggestionsEn,
  ...starterTasksEn,
  ...projectsEn,
  ...sourceControlNoticeEn,
  ...repositoryCreateEn,
  ...guidedSignInEn,
  ...keptSignInsEn,
  ...sshServersEn,
  ...settingsEn,
  ...skillLibraryEn,
  ...modelConnectionsEn,
  ...modelSetupEn,
  ...nimboEn,
  ...environmentEditorEn,
  ...environmentActionsEn,
  ...taskPageEn,
  ...chatStepsEn,
  ...conversationActivityEn,
  ...mcpSessionEn,
  ...mcpServersEn,
  ...mcpAddEn,
  ...mcpServiceEn,
  ...messageQueueEn,
  ...forkBlockedEn,
  ...queueStallEn,
  ...restoreEn,
  ...forkDialogEn,
  ...forkRefusedEn,
  ...sideChatsEn,
  ...restoreDialogEn,
  ...goalEn,
} as const;

export type TranslationKey = keyof typeof en;
