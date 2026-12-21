// Messages queued behind a running task (`composer/PendingMessageQueue.tsx`):
// each one's state, editing and deleting it, adding it to the run in progress,
// and why it was not added.

export const messageQueueEn = {
  'queue.region': 'Queued messages',
  'queue.countOne': '1 pending',
  'queue.countMany': '{count} pending',
  'queue.afterThisTurn': 'sent after this run',
  'queue.steerHint': '{keys} to add to this run',
  'queue.state.editing': 'Editing',
  'queue.state.refused': 'Not sent',
  'queue.state.sending': 'Adding',
  'queue.state.sendingTitle':
    'Goes in before its next tool call; if this run answers first, it starts the next run.',
  'queue.paused.stopped': 'Paused: stopped',
  'queue.paused.failed': 'Paused: the last run failed',
  'queue.paused.archived': 'Paused: archived',
  'queue.resume': 'Continue',
  'queue.resumeLabel': 'Continue sending queued messages',
  'queue.edit': 'Edit',
  'queue.editLabel': 'Edit queued message',
  'queue.delete': 'Delete',
  'queue.deleteLabel': 'Delete queued message',
  'queue.sendNow': 'Add to this run',
  'queue.sendNowLabel': 'Add to the run in progress',
  'queue.sendNowFiles':
    'A message with files starts a run of its own; it cannot join the run in progress.',
  'queue.notDelivered.turnEnded': 'The run just ended; this message goes next.',
  'queue.notDelivered.unreachable':
    'Could not reach the host of this run; it will be sent when the run ends.',
  'queue.notDelivered.other': 'The run did not take it; it will be sent when the run ends.',
  'queue.sendNowRefused.notRunning': 'This run is stopping; the message stays in line.',
  'queue.sendNowRefused.unsupported':
    'This task cannot take messages mid-run; it will be sent when the run ends.',
  'queue.save': 'Save',
  'queue.saving': 'Saving…',
  'queue.cancelEdit': 'Cancel',
  'queue.editHint': 'Held while you edit; nothing behind it is sent · ⏎ save · Esc cancel',
  'queue.emptyPrompt': 'A queued message cannot be empty.',
  'queue.conflict':
    'This message changed in another tab. The card shows the latest version; your text is kept here.',
  'queue.gone': 'This message was already sent or removed. Your text is kept here.',
  'queue.latest': 'Latest:',
  'queue.dismiss': 'Dismiss',
  'queue.removed': 'Message removed',
  'queue.attachmentsOne': '1 attachment',
  'queue.attachmentsMany': '{count} attachments',
};
