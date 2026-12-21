// What the conversation page says around its messages: the names of its
// regions, a run's usage line (in the Context tab), what a fork or a stop
// reports, and the workspace panels while their code loads.
//
// A count is a placeholder, so each language puts it where its grammar does.

export const conversationPageEn = {
  'conversationPage.progress': 'Task progress',
  'conversationPage.activity': 'Agent activity',
  'conversationPage.usage': 'Usage',
  'conversationPage.runUsage': 'Run usage',
  'conversationPage.modelCalls.one': '{count} model call',
  'conversationPage.modelCalls.other': '{count} model calls',
  'conversationPage.inputTokens': '{count} input tokens',
  'conversationPage.outputTokens': '{count} output tokens',
  'conversationPage.reportedByAgent': 'Reported by agent.',
  'conversationPage.reportedByAgentTitle':
    'Only model calls the agent can tie to this run are counted; Codex subagent work that continues after the run is not.',
  'conversationPage.forked': 'Task forked',
  'conversationPage.forkedFrom': 'Forked from',
  'conversationPage.forkFailed': 'Could not fork the task',
  'conversationPage.forkSharedTitle': 'Fork into the shared workspace?',
  'conversationPage.rewindSharedTitle': 'Edit & rewind into the shared workspace?',
  'conversationPage.forkSharedWorkspace':
    'The new task gets a conversation of its own, but it works in this task’s workspace: the same sandbox and the same files, Git included. Nothing is copied.',
  'conversationPage.forkSharedConfirm':
    'A change either task makes shows in the other at once, so running both at the same time can make their edits conflict or overwrite each other.',
  'conversationPage.forkSharedAction': 'Fork',
  'conversationPage.rewindSharedAction': 'Edit & rewind',
  'conversationPage.forkSharedCancel': 'Cancel',
  'conversationPage.stopFailed': 'Could not stop this run',
  'conversationPage.loadingTerminal': 'Loading terminal…',
  'conversationPage.loadingFiles': 'Loading files…',
  'conversationPage.loadingTrajectory': 'Loading trajectory…',
  'conversationPage.loadingDetails': 'Loading details…',
  'conversationPage.loadingChanges': 'Loading changes…',
  'conversationPage.loadingSideChat': 'Loading side chat…',
};
