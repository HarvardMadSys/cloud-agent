import { english } from '../english';

/** Why a fork could not be made, as the service says it. Its sentences are found by their text. */
export const forkRefusedEn = english({
  'fork.refused.room':
    'This server has no room for a copy of the files now. Try again later, or start a new chat in the same workspace.',
  'fork.refused.diskFull':
    'The disk is too full for a copy of the files. Try again later, or start a new chat in the same workspace.',
  'fork.refused.tooSlow':
    'Copying the files took too long. Try again later, or start a new chat in the same workspace.',
  'fork.refused.tooLarge':
    'The files are too many or too large to copy. Start a new chat in the same workspace instead.',
  'fork.refused.notStarted': 'The sandbox did not answer, so its files were not copied. Try again.',
  'fork.refused.notWritable':
    'The files could not be put back to that message, because one of them cannot be replaced. Fork the latest message instead, or start a new chat in the same workspace.',
  'fork.refused.slots':
    "This task's workspace already has as many chats as it can hold, side chats included. Delete one under Side chats in the workspace panel, or another chat that shares the workspace, or start a new task.",
  'fork.refused.workspaceBusy':
    'Another chat is working in this sandbox, so its files cannot be copied now. Try again when it has finished.',
  'fork.refused.copyUnavailable':
    "This chat's server cannot take a copy of its files now. Try again later, or start a new chat in the same workspace.",
  'fork.refused.unanswered': "The chat's sandbox did not answer, so the Fork was ended. Try again.",
  'fork.refused.givenUp':
    "The chat's sandbox did not answer, so the Fork was given up. New messages and Forks of this chat wait until it is over, at most about 15 minutes, or 25 if the chat has plugins.",
  'fork.refused.stillMade':
    'A Fork of this chat is still being made. If it was interrupted, the chat is free again within about 15 minutes, or 25 if it has plugins.',
  'fork.refused.pointTooFar':
    'This chat is too long to fork at this message. Fork it at an earlier message instead.',
  'fork.refused.pointUnknown':
    "This chat cannot be forked at this message, because the agent's own history does not match the chat. You can go on with the chat. A Fork at another message may still work.",
  // From a host that has not been updated.
  'fork.refused.pointUnknownEarlier':
    "This chat cannot be forked at this message, because the agent's own history does not match the chat. You can go on with the chat, and fork it at a message you send after this.",
});
