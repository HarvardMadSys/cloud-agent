// A conversation's state as the task list and the admin pages name it, its
// execution history, and how its Markdown names an image. The state of a
// conversation waiting for its agent's sign-in is in `./subscriptionSignIn.ts`.

export const conversationEn = {
  'conversation.state.queued': 'Queued',
  'conversation.state.running': 'Running',
  'conversation.state.idle': 'Idle',
  'conversation.state.failed': 'Failed',
  'conversation.state.done': 'Done',
  'conversation.state.stopped': 'Stopped',
  'conversation.executionHistory': 'Execution history ({count})',
  'conversation.viewingExecution': 'Viewing execution {number}',
  'conversation.executionHistoryHint': 'Select a past execution to view its recorded activity.',
  'conversation.markdownImage': 'Image: {alt}',
  'conversation.markdownImageUntitled': 'Image',
};
