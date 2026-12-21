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
  'conversationPage.forkedFrom': 'Forked from',
  'conversationPage.forkFailed': 'Could not fork the task',
  // Forks: the confirmation, the progress and its result, why a Fork control
  // is unavailable, and where a fork came from.
  'fork.dialog.forkTitle': 'Fork this task?',
  'fork.dialog.rewindTitle': 'Edit and rewind?',
  'fork.dialog.forkBody':
    'A new task continues this conversation from that point, with a copy of the agent’s session.',
  'fork.dialog.rewindBody':
    'A new task continues this conversation from before this message, with the message in its box for you to edit and send.',
  'fork.dialog.shared':
    'Both tasks share one workspace: the same files and Git repository. A change made in either shows in both, and runs in both at once can overwrite each other’s edits.',
  'fork.dialog.rewindFiles':
    'Rewinding does not undo file changes. The files stay as they are now, including changes made after that point.',
  'fork.dialog.cancel': 'Cancel',
  'fork.dialog.confirmFork': 'Fork',
  'fork.dialog.confirmRewind': 'Fork and edit',
  'fork.creating': 'Creating fork…',
  'fork.ready': 'Fork created',
  'fork.open': 'Open fork',
  'fork.wait': 'A fork is being created. Wait for it to finish.',
  'fork.blocked.running': 'Wait for the run to finish.',
  'fork.blocked.forking': 'A fork of this task is being created. Wait for it to finish.',
  'fork.blocked.not_succeeded':
    'This run did not finish successfully. Fork from an earlier reply instead.',
  'fork.blocked.runtime': 'This agent cannot fork a session.',
  'fork.blocked.subscription': 'A run on your own subscription cannot be forked yet.',
  'fork.blocked.host': 'The machine this task runs on cannot fork sessions.',
  'fork.blocked.session': 'The agent’s saved session is not ready to fork.',
  'fork.blocked.workspace': 'This task has no workspace to fork.',
  'fork.blocked.archived': 'Unarchive this task to fork it.',
  'fork.blocked.unknown': 'This run cannot be forked right now.',
  'fork.sharedWorkspace': 'Shared workspace',
  'fork.sharedWorkspaceTitle':
    'This task is a fork of “{title}”. Both use the same files and Git repository, so a change in one shows in the other.',
  'fork.sharedWorkspaceTitleAnother':
    'This task is a fork. It uses the same files and Git repository as the task it came from, so a change in one shows in the other.',
  'fork.from': 'Forked from “{title}”',
  'fork.fromAnother': 'Forked from another task',
  'fork.fromDeleted': 'Forked from a task that was deleted',
  'fork.atTurn': 'at turn {turn}',
  'fork.inheritedNote': 'The steps above are that task’s, up to the fork.',
  'fork.inheritedLoading': 'Loading the steps this fork continues from…',
  'fork.inheritedUnavailable':
    'The steps this fork continues from could not be loaded. The original task still has them.',
  'fork.inheritedPartial':
    'The earliest steps this fork continues from could not be loaded. The steps above are the rest, up to the fork.',
  'fork.retry': 'Try again',
  'fork.openParent': 'Open the original task',
  'conversationPage.stopFailed': 'Could not stop this run',
  'conversationPage.loadingTerminal': 'Loading terminal…',
  'conversationPage.loadingFiles': 'Loading files…',
  'conversationPage.loadingTrajectory': 'Loading trajectory…',
  'conversationPage.loadingDetails': 'Loading details…',
  'conversationPage.loadingChanges': 'Loading changes…',
  'conversationPage.loadingSideChat': 'Loading side chat…',
};
