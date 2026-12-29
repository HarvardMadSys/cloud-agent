import { english } from '../english';

export const conversationPageEn = english({
  'conversationPage.progress': 'Task progress',
  'conversationPage.activity': 'Agent activity',
  'conversationPage.runActivity': 'Run {turn} agent activity',
  'conversationPage.usage': 'Usage',
  'conversationPage.runUsage': 'Run usage',
  'conversationPage.inputTokens': '{count} input tokens',
  'conversationPage.outputTokens': '{count} output tokens',
  'conversationPage.reportedByAgentTitle':
    'Reported by the agent. Only model calls it can tie to this run are counted; Codex subagent work that continues after the run is not.',
  'conversationPage.forkedFrom': 'Forked from',
  'conversationPage.forkFailed': 'Could not fork the task',
  'fork.dialog.forkTitle': 'Fork this task?',
  'fork.dialog.rewindTitle': 'Edit and rewind?',
  'fork.dialog.joinTitle': 'Start a new chat in this workspace?',
  'fork.dialog.cancel': 'Cancel',
  'fork.creating': 'Creating fork…',
  'fork.creatingChat': 'Starting chat…',
  'fork.ready': 'Fork created',
  'fork.readyOtherFiles':
    'Fork created. The files of that point are no longer saved, so it has them as they are now.',
  'fork.open': 'Open fork',
  'fork.readyChat': 'Chat started',
  'fork.openChat': 'Open chat',
  'fork.wait': 'A fork is being created. Wait for it to finish.',
  'fork.sharedWorkspace': 'Shared workspace',
  'fork.sharedWorkspaceTitle':
    'This task is a fork of “{title}”. Both use the same files and Git repository, so a change in one shows in the other.',
  'fork.sharedWorkspaceTitleAnother':
    'This task is a fork. It uses the same files and Git repository as the task it came from, so a change in one shows in the other.',
  'fork.from': 'Forked from “{title}”',
  'fork.fromAnother': 'Forked from another task',
  'fork.fromDeleted': 'Forked from a task that was deleted',
  'fork.atTurn': 'at turn {turn}',
  'fork.inheritedLoading': 'Loading the steps this fork continues from…',
  'fork.inheritedUnavailable': 'The steps this fork continues from could not be loaded.',
  'fork.inheritedPartial': 'The earliest steps this fork continues from could not be loaded.',
  'fork.retry': 'Retry',
  'fork.openParent': 'Open the original task',
  'conversationPage.stopTooLate': 'This run had already ended. Nothing was stopped.',
  'conversationPage.stopFailed': 'Could not stop this run',
});
