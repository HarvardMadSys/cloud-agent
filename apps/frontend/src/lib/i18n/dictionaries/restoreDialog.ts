import { english } from '../english';

/** The dialog that restores the workspace's files, and what was restored: both load when needed. */
export const restoreDialogEn = english({
  'restore.done': 'Files restored to before run {turn}',
  'restore.doneElsewhere': 'Files restored to before run {turn} of another task',
  'restore.partly': 'Only some files were restored to before run {turn}',
  'restore.undone': 'The restore of the files was undone',
  'restore.partlyUndone': 'Only some files were put back',
  'restore.unanswered': 'It is not known whether the files were restored',
  'restore.putBack': 'Put back',
  'restore.again': 'Restore again',
  'restore.title': 'Restore files to before run {turn}?',
  'restore.undoTitle': 'Put the files back?',
  'restore.scope':
    'This covers every change since then, including those of other tasks on these files and your own. You can put the files back afterwards.',
  'restore.undoScope':
    'The files go back to how they were just before the restore. Every change since then is covered.',
  'restore.againTitle': 'Restore the files again?',
  'restore.againScope':
    'The files go back to how they were just before they were put back. Every change since then is covered.',
  'restore.aboutName': 'what is restored',
  'restore.aboutPackages':
    'Installed packages and caches, such as node_modules and .venv, stay as they are. Install them again if they no longer fit.',
  'restore.aboutOpen': 'A program that stays open may keep using the files it has open.',
  'restore.aboutAgents': 'The agents that share these files are told about it in their next run.',
  'restore.failed': 'Could not restore the files.',
  'restore.comparing': 'Comparing the files…',
  'restore.compareFailed': 'Could not compare the files.',
  'restore.nothing': 'The files are already as they were.',
  'restore.goes.one': '{count} file will be deleted',
  'restore.goes.other': '{count} files will be deleted',
  'restore.changes.one': '{count} file will go back to its earlier contents',
  'restore.changes.other': '{count} files will go back to their earlier contents',
  'restore.returns.one': '{count} deleted file will come back',
  'restore.returns.other': '{count} deleted files will come back',
  'restore.leftAlone.one':
    '{count} file will stay as it is, because it cannot be saved or replaced',
  'restore.leftAlone.other':
    '{count} files will stay as they are, because they cannot be saved or replaced',
  'restore.more': 'and {count} more',
  'restore.confirm': 'Restore files',
  'restore.withRewind': 'Also restore the files to before run {turn}',
  'restore.confirmRewind': 'Restore and edit',
  'restore.partlyStopped':
    'Only some files were restored, so the task was not rewound. Look at what is left.',
  'restore.restoring': 'Restoring…',
  'restore.close': 'Close',
});
