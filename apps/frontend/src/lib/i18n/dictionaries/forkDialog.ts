import { english } from '../english';

/** What the dialog before a fork says, which loads once the task's page is open. */
export const forkDialogEn = english({
  'fork.dialog.forkBody': 'A new task continues this conversation from that point.',
  'fork.dialog.rewindBody':
    'A new task continues from before this message, with the message in its box to edit and send.',
  'fork.dialog.ownFilesThen':
    'It gets its own copy of the files, as they were at that point. This task stays as it is.',
  'fork.dialog.ownFiles': 'It gets its own copy of the files. This task stays as it is.',
  'fork.dialog.filesUnsaved':
    'The files of that point were not saved, so they are copied as they are now.',
  'fork.dialog.aboutName': 'what is copied',
  'fork.dialog.aboutCopied':
    'Changes that are not committed are copied, and so are installed packages, as they are now. The new task gets its own Git branch.',
  'fork.dialog.aboutLeft': 'Running programs and open terminals are not copied.',
  'fork.dialog.joinBody':
    'It continues this conversation and works on the same files as this task.',
  'fork.dialog.shared':
    'Both tasks share one workspace, so a change in either shows in both, and runs in both at once can overwrite each other’s edits.',
  'fork.dialog.confirmFork': 'Fork',
  'fork.dialog.confirmRewind': 'Fork and edit',
  'fork.dialog.confirmJoin': 'Start chat',
});
