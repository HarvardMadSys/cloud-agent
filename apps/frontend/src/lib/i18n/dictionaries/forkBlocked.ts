import { english } from '../english';

/** Why a run cannot be forked. No text of a new task, which would load it first. */
export const forkBlockedEn = english({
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
});
