import { english } from '../english';

/** Why a turn that no server has taken is not starting. */
export const queueStallEn = english({
  'jobPage.queueStall.title': 'Not starting yet.',
  'jobPage.queueStall.executionUnconfigured':
    'It starts once an administrator completes the setup in Admin › Settings.',
  'jobPage.queueStall.noHost':
    'No server that can run this turn is online right now; it starts when one is back.',
  'jobPage.queueStall.serverUpdate': 'Its server is being updated. It starts after that.',
  'jobPage.queueStall.notStarting':
    'No turn is running on this service right now; this one starts when they do.',
  'jobPage.queueStall.diskFull':
    'It starts once the server has room to save this chat’s files from its last run.',
  'jobPage.queueStall.storageLow':
    'The servers are short of storage or memory for a new sandbox. It starts once one has room.',
  'jobPage.queueStall.restoreFailed':
    'A server could not restore this chat’s sandbox from its saved copy. It is tried again.',
  'jobPage.queueStall.serverRemoved':
    'Its server was removed, so it starts only if an administrator adds that server back.',
  'jobPage.queueStall.serverFull': 'Waiting for a free place on this task’s server',
  'jobPage.queueStall.newTask': 'To go on now, start a new task.',
});
