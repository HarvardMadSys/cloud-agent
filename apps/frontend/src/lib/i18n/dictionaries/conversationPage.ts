// What the conversation page says around its messages: the names of its
// regions, the usage line under the latest reply, what a fork or a stop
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
  'conversationPage.usageUnavailable': 'Token totals are unavailable.',
  'conversationPage.reportedByAgent': 'Reported by agent.',
  'conversationPage.reportedByAgentTitle':
    'Only model calls the agent can tie to this turn are counted; Codex subagent work that continues after the turn is not.',
  'conversationPage.forked': 'Conversation forked',
  'conversationPage.forkFailed': 'Could not fork the conversation',
  'conversationPage.forkSharedConfirm':
    'This creates another chat sharing the same workspace. Concurrent edits can conflict or overwrite each other. Continue?',
  'conversationPage.stopFailed': 'Could not stop this run',
  'conversationPage.loadingTerminal': 'Loading terminal…',
  'conversationPage.loadingFiles': 'Loading files…',
  'conversationPage.loadingTrajectory': 'Loading trajectory…',
  'conversationPage.loadingDetails': 'Loading details…',
  'conversationPage.loadingChanges': 'Loading changes…',
  'conversationPage.loadingSideChat': 'Loading side chat…',
};
