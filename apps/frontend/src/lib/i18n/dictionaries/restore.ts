import { english } from '../english';

/** What a conversation says of restoring the workspace's files. */
export const restoreEn = english({
  'restore.action': 'Restore files',
  'restore.tip': 'Restore files to before this run',
  'restore.blocked.archived': 'Unarchive this task to restore its files.',
  'restore.notSaved.other_run':
    'The files before this run were not saved: another task was changing them.',
  'restore.notSaved.stopped': 'The files before this run were not saved: the run was stopped.',
  'restore.notSaved.too_large': 'The files before this run were not saved: they are too large.',
  'restore.notSaved.timed_out': 'The files before this run were not saved: it took too long.',
  'restore.notSaved.failed': 'The files before this run were not saved: something went wrong.',
  'restore.cancel': 'Cancel',
  'restore.outdated': 'The files were used since. Look at what would change now.',
  'restore.noAnswer': 'It is not known whether the files were restored.',
  'restore.noLongerSaved': 'These files are no longer saved. Only the most recent runs’ are kept.',
});
