// A conversation's composer: its send, queue and steer actions, the options
// that hold its secondary prompt controls, and the status line on top of it; and
// the task page's frame around it: the view switcher, run controls, workspace
// toggle and tabs, the line a queued turn shows before it starts, and what the
// page says while a task loads or when it cannot.

export const composerEn = {
  'composer.send': 'Send',
  'composer.sendHint': 'Send — Enter to send, Shift+Enter for a new line',
  'composer.queue': 'Queue',
  'composer.queueHint': 'Send after the current run finishes',
  'composer.steer': 'Steer now',
  'composer.steerHint': 'Redirect the agent now: it reads this before its next tool call — {keys}',
  'composer.options': 'Prompt options',
  'composer.followUp': 'Add a follow-up',
  'composer.followUpPlaceholder': 'Add a message for the agent, / for commands',
  // Above the box while the sandbox is stopped for inactivity (`TaskContinuity.tsx`).
  'composer.sandboxAsleep':
    'This task’s sandbox stopped after a period of inactivity. Your next message restarts it with its files and conversation.',
  // In place of the box once the agent's session is lost.
  'composer.continueRepository':
    'This task can’t take more messages. A new task keeps its repository, agent and model, but not this conversation or changes that weren’t pushed.',
  'composer.continueScratch':
    'This task can’t take more messages. A new task in Scratch keeps its agent and model, but not this conversation or these files.',
  'composer.continueInNewTask': 'Continue in a new task',
  'composer.runtimeRestores': 'Restores any saved changes · {runtime}',
  'composer.runtimeInherits': 'Continues with {runtime}',
  'composer.todos': 'To-dos',
  'composer.todosProgress': '{done} of {total}',
  // The to-dos' accessible name: it starts with what is shown, "To-dos 6 of 6".
  'composer.todosLabel': 'To-dos {done} of {total} done',
  // Improve prompt (`composer/PromptRewrite.tsx`), in both composers.
  'rewrite.button': 'Improve prompt',
  'rewrite.hint': 'Improves this draft with the selected model. Nothing is sent to the agent.',
  'rewrite.clarify': 'Ask clarification questions first',
  'rewrite.questionsTitle': 'Add a few details',
  'rewrite.questionsHint': 'Answer these questions to create a more complete prompt.',
  'rewrite.generate': 'Generate prompt',
  'rewrite.generating': 'Improving…',
  'rewrite.asking': 'Preparing questions…',
  'rewrite.cancel': 'Cancel',
  'rewrite.error': 'Could not improve your prompt. Please try again.',
  'rewrite.invalidResponse': "The model's answer was incomplete. Please try again.",
  'rewrite.applied': 'Prompt improved. Review it before sending.',
  // Why the service would not improve a prompt, by its codes
  // (`lib/api/promptRewrite.ts`): in English, as the service says it.
  'rewrite.refused.running':
    'Another prompt of yours is still being improved. Wait for it or cancel it.',
  'rewrite.refused.limit': 'Too many prompt improvements in the last hour. Try again later.',
  'rewrite.refused.quota':
    "The model's quota or request limit was reached. Please try again later.",
  'rewrite.refused.unavailable': 'Improve prompt is temporarily unavailable. Please try again.',
  'rewrite.refused.model':
    'The selected model cannot be used to improve prompts. Choose another model.',
  'rewrite.refused.starting': 'The selected model is starting up. Please try again shortly.',
  'rewrite.refused.incomplete':
    'The model did not return a complete improved prompt. Please try again.',
  'rewrite.refused.request': 'Check the draft, the model and the answers.',
  // The improved prompt, offered beside the draft it would replace
  'rewrite.previewTitle': 'Improved prompt',
  'rewrite.previewHint': 'Your draft is unchanged until you choose Use this.',
  'rewrite.use': 'Use this',
  'rewrite.keep': 'Keep mine',
  'rewrite.revert': 'Revert',
  'rewrite.revertHint': 'Put your own draft back',
  'jobPage.views': 'Run views',
  // The buttons capitalize these with CSS, so their accessible names stay
  // lowercase, as people's screen readers and the page's tests already know them.
  'jobPage.view.chat': 'chat',
  'jobPage.view.trajectory': 'trajectory',
  'jobPage.view.context': 'context',
  'jobPage.showActivity': 'Show to-dos and subagents',
  'jobPage.hideActivity': 'Hide to-dos and subagents',
  'jobPage.activity': 'To-dos and subagents',
  'jobPage.changes': 'Changes',
  'jobPage.stop': 'Stop',
  'jobPage.stopping': 'Stopping…',
  'jobPage.stopTitle': 'Stop run (Esc)',
  'jobPage.openWorkspace': 'Open workspace',
  'jobPage.closeWorkspace': 'Close workspace',
  'jobPage.waitingToStart': 'Waiting to start',
  'jobPage.waitingForOwnTasks': 'Waiting for one of your other tasks to finish',
  'jobPage.queueStall.title': 'Not starting yet.',
  'jobPage.queueStall.executionUnconfigured':
    'This service cannot hand turns to its servers until an administrator completes its setup in Admin › Settings. Your turn stays queued and starts once turns can run again.',
  'jobPage.queueStall.noHost':
    'No server that can run this turn is online right now. It stays queued and starts when one is back.',
  'jobPage.queueStall.notStarting':
    'Turns are waiting and none is running on this service right now. This one stays queued and starts when they do.',
  'jobPage.terminal': 'Terminal',
  'jobPage.files': 'Files',
  'jobPage.loading': 'Loading task…',
  'jobPage.loadFailed': 'Could not load this task',
  'jobPage.notFound': 'Task not found',
  'jobPage.notFoundBody': 'It may have been pruned, or the link is stale.',
  'jobPage.backHome': 'Back to tasks',
};
