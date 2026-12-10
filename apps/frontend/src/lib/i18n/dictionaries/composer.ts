// A conversation's composer: its send, queue and steer actions, the options
// that hold its secondary prompt controls, and the To-dos strip above it; and
// the task page's frame around it: the view switcher, run controls, workspace
// toggle and tabs, the line a queued turn shows before it starts, and what the
// page says while a task loads or when it cannot.

export const composerEn = {
  'composer.send': 'Send',
  'composer.sendHint': 'Send — Enter to send, Shift+Enter for a new line',
  'composer.queue': 'Queue',
  'composer.queueHint': 'Send after the current turn finishes',
  'composer.steer': 'Steer now',
  'composer.steerHint': 'Send into the current turn — {keys}',
  'composer.options': 'Prompt options',
  'composer.followUp': 'Add a follow-up',
  'composer.followUpPlaceholder': 'Message or run a task, / commands, @ files or sessions',
  'composer.contextLost': 'Unable to reconnect this chat',
  'composer.runtimeNew': 'Start a new chat · {runtime}',
  'composer.runtimeRestores': 'Restores any saved changes · {runtime}',
  'composer.runtimeInherits': 'Inherits {runtime}',
  'composer.todos': 'To-dos',
  'composer.todosInProgress': '{count} in progress',
  'composer.todosPending': '{count} pending',
  'composer.todosCompleted': '{count} completed',
  'composer.todosCount': '{count} total',
  'jobPage.views': 'Run views',
  // The buttons capitalize these with CSS, so their accessible names stay
  // lowercase, as people's screen readers and the page's tests already know them.
  'jobPage.view.chat': 'chat',
  'jobPage.view.trajectory': 'trajectory',
  'jobPage.view.context': 'context',
  'jobPage.showActivity': 'Show tasks and subagents',
  'jobPage.hideActivity': 'Hide tasks and subagents',
  'jobPage.activity': 'Tasks and subagents',
  'jobPage.changes': 'Changes',
  'jobPage.stop': 'Stop',
  'jobPage.stopping': 'Stopping…',
  'jobPage.stopTitle': 'Stop run (Esc)',
  'jobPage.openWorkspace': 'Open workspace',
  'jobPage.closeWorkspace': 'Close workspace',
  'jobPage.waitingToStart': 'Waiting to start',
  'jobPage.terminal': 'Terminal',
  'jobPage.files': 'Files',
  'jobPage.loading': 'Loading job…',
  'jobPage.loadFailed': 'Could not load this job',
  'jobPage.notFound': 'Job not found',
  'jobPage.notFoundBody': 'It may have been pruned, or the link is stale.',
  'jobPage.backHome': 'Back to Agents',
};
